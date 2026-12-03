import pytest
from pumpbot.four_lane_paper_observer import FourLanePaperObserver
from pumpbot.live_exec_sim import Intent, VirtualWallet


def adapters_noop():
    return {k: (lambda summary: None) for k in "ABCD"}


def make_observer(adapters=None):
    return FourLanePaperObserver(adapters or adapters_noop(),
        {k: VirtualWallet(k, 10, gas_quote=0) for k in "ABCD"})


def ev(mint="M", q=100, t=1000):
    return [("trade", {"mint":mint,"quote_reserves":q,"token_reserves":t,"fee_bps":0})]


def test_four_lane_contract_requires_exact_four_wallets_and_adapters():
    with pytest.raises(ValueError):
        FourLanePaperObserver({"A":lambda _:None}, {"A":VirtualWallet("A",10)})


def test_signal_intent_cannot_fill_on_signal_event_and_wallets_isolated():
    def signal(summary):
        if summary["signature"] == "sig1":
            return [Intent("A","M","buy",summary["received_ms"],1,1)]
    adapters=adapters_noop(); adapters["A"]=signal
    observer=make_observer(adapters)
    first=observer.process_transaction({"signature":"sig1","received_ms":100},ev(),"sig1",1,100)
    assert first["submitted"] and observer.coordinator.wallets["A"].position is None
    observer.process_transaction({"signature":"sig2","received_ms":102},ev(),"sig2",2,102)
    assert observer.coordinator.wallets["A"].position is not None
    assert all(observer.coordinator.wallets[k].position is None for k in "BCD")


def test_observer_restart_preserves_checkpoint_and_wallets():
    adapters=adapters_noop()
    observer=make_observer(adapters)
    observer.process_transaction({"signature":"s1","received_ms":100},ev(),"s1",1,100)
    restored=FourLanePaperObserver.from_snapshot(observer.snapshot(),adapters)
    assert restored.sequence==1 and restored.last_slot==1
    assert restored.process_transaction({"signature":"s2","received_ms":101},ev(),"s2",2,101)["execution"]["status"]=="applied"


def test_observer_rejects_out_of_order_input_and_zero_delay_signal():
    observer=make_observer()
    observer.process_transaction({"signature":"s1","received_ms":100},ev(),"s1",2,100)
    with pytest.raises(ValueError):
        observer.process_transaction({"signature":"s0","received_ms":99},ev(),"s0",1,99)
    adapters=adapters_noop()
    adapters["A"]=lambda summary:[Intent("A","M","buy",summary["received_ms"],0,1)]
    broken=make_observer(adapters)
    with pytest.raises(ValueError):
        broken.process_transaction({"signature":"s1","received_ms":100},ev(),"s1",1,100)


def test_adapter_failure_fails_closed():
    adapters=adapters_noop()
    adapters["C"]=lambda _: (_ for _ in ()).throw(RuntimeError("failed"))
    observer=make_observer(adapters)
    with pytest.raises(RuntimeError, match="quarantined"):
        observer.process_transaction({"signature":"s1","received_ms":100},ev(),"s1",1,100)
    assert observer.poisoned
    restored = FourLanePaperObserver.from_snapshot(observer.snapshot(), adapters_noop())
    assert restored.poisoned
    with pytest.raises(RuntimeError, match="quarantined"):
        restored.process_transaction({"signature":"s2","received_ms":101},ev(),"s2",2,101)


def test_duplicate_signature_does_not_rerun_strategy_callbacks():
    calls=[]
    adapters=adapters_noop()
    adapters["A"]=lambda summary: calls.append(summary["signature"])
    observer=make_observer(adapters)
    observer.process_transaction({"signature":"s1","received_ms":100},ev(),"s1",1,100)
    duplicate=observer.process_transaction({"signature":"s1","received_ms":101},ev(),"s1",1,101)
    assert duplicate["execution"]["status"]=="duplicate"
    assert calls==["s1"]


def test_canonical_dispatch_processes_multiple_mints_once_per_transaction():
    from types import SimpleNamespace

    seen = {lane: [] for lane in "ABCD"}
    adapters = {lane: (lambda summary, lane=lane: seen[lane].append(summary["mint"]))
                for lane in "ABCD"}
    observer = make_observer(adapters)
    launches = {
        mint: SimpleNamespace(created_at=100, creator="creator", quote_mint="SOL", symbol=mint)
        for mint in ("M1", "M2")
    }
    events = [
        ("trade", {"mint": "M1", "timestamp": 101, "user": "buyer1", "is_buy": True,
                   "sol_amount": 600000000, "token_amount": 1000000,
                   "virtual_sol_reserves": 100000000000, "virtual_token_reserves": 1000000000}),
        ("trade", {"mint": "M2", "timestamp": 101, "user": "buyer2", "is_buy": True,
                   "sol_amount": 700000000, "token_amount": 1000000,
                   "virtual_sol_reserves": 120000000000, "virtual_token_reserves": 1000000000}),
    ]

    result = observer.process_canonical_transaction(events, launches, "multi-mint", 10, 1000)

    assert result["execution"]["status"] == "applied"
    assert result["summaries_processed"] == 2
    assert observer.coordinator.applied_transactions == 1
    assert observer.sequence == 1
    for lane in "ABCD":
        assert seen[lane] == ["M1", "M2"]

    duplicate = observer.process_canonical_transaction(events, launches, "multi-mint", 10, 1001)
    assert duplicate["execution"]["status"] == "duplicate"
    assert duplicate["summaries_processed"] == 0
    assert observer.coordinator.applied_transactions == 1
    for lane in "ABCD":
        assert seen[lane] == ["M1", "M2"]


def test_summary_batch_rejects_mismatched_transaction_signature():
    observer = make_observer()
    with pytest.raises(ValueError, match="every summary"):
        observer.process_transaction(
            [{"signature": "wrong"}, {"signature": "right"}],
            ev(), "right", 1, 100
        )


def test_default_adapters_emit_on_multi_buyer_and_isolate_lanes():
    from pumpbot.four_lane_adapters import make_default_adapters
    from types import SimpleNamespace

    adapters = make_default_adapters(stake=1.0, delay_ms=10, min_buyers=2)
    observer = make_observer(adapters)
    launches = {
        "M1": SimpleNamespace(created_at=100, creator="creator", quote_mint="SOL", symbol="M1"),
    }
    events_single = [
        ("trade", {"mint": "M1", "timestamp": 101, "user": "buyer1", "is_buy": True,
                   "sol_amount": 600000000, "token_amount": 1000000,
                   "virtual_sol_reserves": 100000000000, "virtual_token_reserves": 1000000000}),
    ]
    r1 = observer.process_canonical_transaction(events_single, launches, "sig-single", 10, 1000)
    assert r1["submitted"] == []
    assert observer.sequence == 1

    events_multi = [
        ("trade", {"mint": "M1", "timestamp": 105, "user": "buyer1", "is_buy": True,
                   "sol_amount": 600000000, "token_amount": 1000000,
                   "virtual_sol_reserves": 110000000000, "virtual_token_reserves": 900000000}),
        ("trade", {"mint": "M1", "timestamp": 105, "user": "buyer2", "is_buy": True,
                   "sol_amount": 700000000, "token_amount": 1000000,
                   "virtual_sol_reserves": 120000000000, "virtual_token_reserves": 800000000}),
    ]
    r2 = observer.process_canonical_transaction(events_multi, launches, "sig-multi", 11, 1100)
    lanes_submitted = {s["lane"] for s in r2["submitted"]}
    assert "A" in lanes_submitted or "B" in lanes_submitted or "D" in lanes_submitted
    for lane in "ABCD":
        assert observer.coordinator.wallets[lane].position is None


def test_adapters_factory_has_exact_four_lanes():
    from pumpbot.four_lane_adapters import make_default_adapters
    ads = make_default_adapters()
    assert set(ads) == {"A", "B", "C", "D"}
    for a in ads.values():
        assert callable(a)


def test_adapter_state_snapshot_restores_pending_sets_and_portfolio_entry():
    from pumpbot.four_lane_adapters import make_default_adapters
    adapters = make_default_adapters()
    adapters["A"].pending["M"] = {"signal_ms": 10, "signal_wallet": "w", "buyers": {"w", "w2"}}
    adapters["A"].entries["M"] = {"entry_price": 2.0, "entry_ms": 10, "signal_wallet": "w", "signature": "s"}
    adapters["A"].open_mint = "M"
    adapters["D"].locked_wallets.add("bad-wallet")
    observer = make_observer(adapters)
    restored = FourLanePaperObserver.from_snapshot(observer.snapshot(), make_default_adapters())
    a = restored.adapters["A"]
    d = restored.adapters["D"]
    assert a.pending["M"]["buyers"] == {"w", "w2"}
    assert a.entries["M"]["entry_price"] == 2.0
    assert a.open_mint == "M"
    assert "bad-wallet" in d.locked_wallets


def test_lane_a_rolling_window_and_cooldown_survive_checkpoint():
    from pumpbot.four_lane_adapters import make_default_adapters

    adapters = make_default_adapters()
    adapters["A"].pending["M"] = {
        "window":[{"received_ms":100,"signature":"s","buyers":["w1"],
                   "buy_sol":0.1,"sell_sol":0.0,"net_buy_sol":0.1,
                   "creator_buy":False,"creator_sell":False,
                   "first_price":1e-8,"final_price":1.1e-8}],
        "last_trade_ms":75,
        "buy_pending":False,
        "last_signal":{"unique_buyers":3,"price_move":0.1},
    }
    observer = make_observer(adapters)
    restored = FourLanePaperObserver.from_snapshot(observer.snapshot(), make_default_adapters())
    state = restored.adapters["A"].pending["M"]
    assert state["window"][0]["signature"] == "s"
    assert state["last_trade_ms"] == 75
    assert state["last_signal"]["unique_buyers"] == 3
    assert restored.adapters["A"].rolling_window_ms == 1000
    assert restored.adapters["A"].reentry_cooldown_ms == 60000


def test_adapter_checkpoint_schema_v5_persists_entry_window_and_diagnostics():
    from pumpbot.four_lane_adapters import make_default_adapters
    adapters = make_default_adapters()
    wallets = {lane: VirtualWallet(lane, 10, gas_quote=0) for lane in "ABCD"}
    observer = FourLanePaperObserver(adapters, wallets, entry_window_seconds=30)
    snapshot = observer.snapshot()
    assert snapshot["schema_version"] == 5
    assert snapshot["entry_window_seconds"] == 30
    assert set(snapshot["diagnostics"]) == set("ABCD")
    assert set(snapshot["adapters"]) == set("ABCD")
    restored = FourLanePaperObserver.from_snapshot(snapshot, make_default_adapters())
    assert restored.sequence == observer.sequence
    assert restored.entry_window_seconds == 30


def test_default_multi_buyer_lanes_require_positive_flow_volume_and_no_creator_sell():
    from pumpbot.four_lane_adapters import make_default_adapters
    adapters = make_default_adapters(stake=1.0, delay_ms=10, min_buyers=2, min_buy_sol=0.5)
    base = {"mint":"M", "signature":"s", "received_ms":100, "buyer_count":2,
            "first_buyer_wallet":"w1", "buyer_wallets":["w1","w2"],
            "buy_sol":1.0, "net_buy_sol":0.8, "creator_sell":False,
            "final_price_sol":1e-8}
    for lane in ("B", "D"):
        assert list(adapters[lane]({**base, "net_buy_sol":0.0}) or []) == []
        assert list(adapters[lane]({**base, "buy_sol":0.1}) or []) == []
        assert list(adapters[lane]({**base, "creator_sell":True}) or []) == []
        assert len(list(adapters[lane](base) or [])) == 1


def test_lane_a_rolling_flow_aggregates_distinct_buyers_across_transactions():
    from pumpbot.four_lane_adapters import LaneAAdapter

    lane = LaneAAdapter(stake=0.01, delay_ms=10)
    def tx(sig, received, buyer, first_price, final_price, **extra):
        row = {
            "mint":"M", "signature":sig, "received_ms":received, "t_plus":10,
            "buyer_wallets":[buyer], "first_buyer_wallet":buyer,
            "buy_sol":0.04, "sell_sol":0.0, "net_buy_sol":0.04,
            "creator_buy":False, "creator_sell":False,
            "first_event_price_sol":first_price, "final_price_sol":final_price,
        }
        row.update(extra)
        return row

    assert lane(tx("s1", 1000, "w1", 1.00e-8, 1.02e-8)) is None
    assert lane(tx("s2", 1200, "w2", 1.03e-8, 1.06e-8)) is None
    intents = list(lane(tx("s3", 1500, "w3", 1.04e-8, 1.10e-8)) or [])

    assert len(intents) == 1
    assert intents[0].lane == "A"
    assert intents[0].side == "buy"
    assert intents[0].trigger == "rolling_flow_1s_2buyers_8to15pct"
    state = lane.pending["M"]
    assert state["buy_pending"] is True
    assert state["last_signal"]["unique_buyers"] == 3
    assert state["last_signal"]["window_transactions"] == 3


def test_lane_a_rolling_flow_fails_closed_on_creator_activity_sell_pressure_and_age():
    from pumpbot.four_lane_adapters import LaneAAdapter

    def feed(lane, last_overrides=None, t_plus=10):
        rows = [
            {"mint":"M","signature":"s1","received_ms":1000,"t_plus":10,"buyer_wallets":["w1"],
             "buy_sol":0.04,"sell_sol":0.0,"net_buy_sol":0.04,"creator_buy":False,"creator_sell":False,
             "first_event_price_sol":1e-8,"final_price_sol":1.02e-8},
            {"mint":"M","signature":"s2","received_ms":1200,"t_plus":10,"buyer_wallets":["w2"],
             "buy_sol":0.04,"sell_sol":0.0,"net_buy_sol":0.04,"creator_buy":False,"creator_sell":False,
             "first_event_price_sol":1.03e-8,"final_price_sol":1.06e-8},
            {"mint":"M","signature":"s3","received_ms":1500,"t_plus":t_plus,"buyer_wallets":["w3"],
             "buy_sol":0.04,"sell_sol":0.0,"net_buy_sol":0.04,"creator_buy":False,"creator_sell":False,
             "first_event_price_sol":1.04e-8,"final_price_sol":1.06e-8},
        ]
        if last_overrides:
            rows[-1].update(last_overrides)
        return [lane(row) for row in rows]

    lane = LaneAAdapter()
    assert feed(lane, {"creator_buy":True})[-1] is None
    lane = LaneAAdapter()
    assert feed(lane, {"creator_sell":True})[-1] is None
    lane = LaneAAdapter()
    assert feed(lane, {"sell_sol":0.04,"net_buy_sol":0.0})[-1] is None
    lane = LaneAAdapter()
    assert feed(lane, {"final_price_sol":1.20e-8})[-1] is None
    lane = LaneAAdapter()
    assert feed(lane, t_plus=31)[-1] is None
    lane = LaneAAdapter()
    assert feed(lane, t_plus=None)[-1] is None


def test_lane_a_rolling_window_expires_old_buyers_and_respects_reentry_cooldown():
    from pumpbot.four_lane_adapters import LaneAAdapter

    lane = LaneAAdapter()
    def row(sig, received, buyer, t_plus=10):
        return {"mint":"M","signature":sig,"received_ms":received,"t_plus":t_plus,
                "buyer_wallets":[buyer],"buy_sol":0.04,"sell_sol":0.0,"net_buy_sol":0.04,
                "creator_buy":False,"creator_sell":False,
                "first_event_price_sol":1e-8,"final_price_sol":1.06e-8}
    assert lane(row("old",1000,"w1")) is None
    assert lane(row("new1",2200,"w2")) is None
    assert lane(row("new2",2300,"w3")) is None
    assert len(lane.pending["M"]["window"]) == 2
    assert lane.pending["M"].get("buy_pending") is not True
    lane = LaneAAdapter()
    lane.pending["M"] = {"window":[],"last_trade_ms":1000,"buy_pending":False}
    assert lane(row("s1",2000,"w1")) is None
    assert lane(row("s2",2200,"w2")) is None
    assert lane(row("s3",2300,"w3")) is None


def test_lane_a_rolling_cooldown_is_recorded_only_after_confirmed_sell_fill():
    from pumpbot.four_lane_adapters import LaneAAdapter

    adapters = {lane: (LaneAAdapter(stake=1.0, delay_ms=1) if lane == "A" else (lambda _: None))
                for lane in "ABCD"}
    observer = make_observer(adapters)
    adapter = adapters["A"]
    adapter.pending["M"] = {"window": [], "last_trade_ms": 0, "buy_pending": True}
    assert observer.coordinator.submit(Intent("A","M","buy",100,1,1.0))
    observer.process_transaction({"signature":"buy-fill","received_ms":102}, ev(), "buy-fill", 1, 102)
    assert adapter.pending["M"]["buy_pending"] is False
    adapter.open_mint = "M"
    adapter.entries["M"] = {"entry_price":1.0,"entry_ms":102,"signal_wallet":"w"}
    assert observer.coordinator.submit(Intent("A","M","sell",103,1,0.0))
    observer.process_transaction({"signature":"sell-fill","received_ms":105}, ev(), "sell-fill", 2, 105)
    assert adapter.open_mint is None
    assert adapter.pending["M"]["last_trade_ms"] == 105


def test_lane_c_confirms_cross_transaction_price_move_without_intra_move():
    from pumpbot.four_lane_adapters import LaneCAdapter
    lane = LaneCAdapter(stake=1.0, delay_ms=10, confirm_ms=1000)
    signal = {"mint":"M", "signature":"s1", "received_ms":100, "slot":10,
              "buyer_count":2, "buy_sol":1.0, "net_buy_sol":0.8,
              "creator_sell":False, "final_price_sol":1e-8,
              "intra_transaction_price_move":0.0}
    same_slot = {**signal, "signature":"s2", "received_ms":200,
                 "final_price_sol":1.06e-8, "intra_transaction_price_move":None}
    later_slot = {**same_slot, "signature":"s3", "received_ms":300, "slot":11}

    assert lane(signal) is None
    # Same-slot transactions cannot confirm an entry.
    assert lane(same_slot) is None
    # A later transaction confirms against the original signal price.
    intents = list(lane(later_slot) or [])
    assert len(intents) == 1
    assert intents[0].lane == "C"
    assert intents[0].side == "buy"
    assert intents[0].trigger == "high_conviction_confirm"
    assert lane.entries["M"]["entry_price"] == 1.06e-8


def test_lane_c_rejects_cross_transaction_move_below_confirmation_threshold():
    from pumpbot.four_lane_adapters import LaneCAdapter
    lane = LaneCAdapter(stake=1.0, delay_ms=10, confirm_ms=1000, min_move=0.05)
    signal = {"mint":"M", "signature":"s1", "received_ms":100, "slot":10,
              "buyer_count":2, "buy_sol":1.0, "net_buy_sol":0.8,
              "creator_sell":False, "final_price_sol":1e-8}
    confirm = {**signal, "signature":"s2", "received_ms":300, "slot":11,
               "final_price_sol":1.04e-8, "intra_transaction_price_move":None}
    assert lane(signal) is None
    assert lane(confirm) is None
    assert "M" in lane.pending


def test_lane_state_reconciles_only_after_virtual_order_outcomes():
    class StatefulAdapter:
        def __init__(self, lane):
            self.lane = lane
            self.entries = {"M": {"entry_price": 1.0, "entry_ms": 100, "signal_wallet": "bad"}}
            self.open_mint = "M"
            self.locked_wallets = set()
        def __call__(self, summary):
            return None

    adapters = {lane: (StatefulAdapter(lane) if lane == "D" else (lambda _: None))
                for lane in "ABCD"}
    observer = make_observer(adapters)
    wallet = observer.coordinator.wallets["D"]
    assert observer.coordinator.submit(Intent("D", "M", "buy", 100, 1, 1.0, expires_ms=1))
    expired = observer.process_transaction(
        {"signature":"expired","received_ms":103}, ev(), "expired", 1, 103
    )
    assert expired["execution"]["outcomes"][0]["status"] == "expired"
    assert "M" not in adapters["D"].entries
    assert adapters["D"].open_mint is None

    # A fresh D position is only cleared and wallet-locked after its sell fills.
    assert observer.coordinator.submit(Intent("D", "M", "buy", 104, 1, 1.0))
    observer.process_transaction({"signature":"buy-fill","received_ms":105}, ev(), "buy-fill", 2, 105)
    adapters["D"].entries["M"] = {"entry_price":1.0,"entry_ms":105,"signal_wallet":"bad"}
    adapters["D"].open_mint = "M"
    assert wallet.position is not None
    assert observer.coordinator.submit(Intent("D", "M", "sell", 106, 1, 0.0))
    sold = observer.process_transaction({"signature":"sell-fill","received_ms":107}, ev(), "sell-fill", 3, 107)
    assert sold["execution"]["outcomes"][0]["status"] == "filled"
    assert "M" not in adapters["D"].entries
    assert adapters["D"].open_mint is None
    assert "bad" in adapters["D"].locked_wallets


def test_four_lane_timer_submits_one_max_hold_exit_without_new_token_summary():
    from pumpbot.four_lane_adapters import make_default_adapters
    adapters = make_default_adapters(stake=1.0, delay_ms=10, max_hold_ms=10)
    observer = make_observer(adapters)
    wallet = observer.coordinator.wallets["A"]
    assert observer.coordinator.submit(Intent("A", "M", "buy", 100, 1, 1.0))
    observer.process_transaction({"signature":"buy","received_ms":101}, ev(), "buy", 1, 101)
    adapters["A"].entries["M"] = {"entry_price":1.0,"entry_ms":101,"signal_wallet":"w"}
    adapters["A"].open_mint = "M"
    first = observer.timer_tick(112)
    second = observer.timer_tick(113)
    assert len(first) == 1
    assert first[0]["trigger"] == "time_cap_timer"
    assert second == []
    assert wallet.pending is not None and wallet.pending.side == "sell"


def test_timer_expires_unfilled_buy_without_waiting_for_another_trade():
    observer = make_observer()
    wallet = observer.coordinator.wallets["A"]
    assert observer.coordinator.submit(Intent("A", "M", "buy", 100, 1, 1.0, expires_ms=1))
    observer.timer_tick(103)
    assert wallet.pending is None
    assert wallet.orders[-1]["status"] == "expired"
    assert observer.diagnostics["A"]["buy_expired"] == 1
    assert observer.diagnostics["A"]["gate_rejections"]["buy_order_expired_by_timer"] == 1


def test_lane_d_locks_all_buyers_from_a_losing_signal_and_blocks_reentry():
    from pumpbot.four_lane_adapters import LaneDAdapter

    adapters = adapters_noop()
    adapters["D"] = LaneDAdapter(stake=0.1, delay_ms=10, min_buyers=2, min_buy_sol=0.5)
    wallets = {lane: VirtualWallet(lane, 10, gas_quote=0) for lane in "ABCD"}
    observer = FourLanePaperObserver(adapters, wallets)

    signal = {
        "mint": "M1", "signature": "s1", "received_ms": 1000,
        "buyer_count": 2, "buyer_wallets": ["w1", "w2"],
        "first_buyer_wallet": "w1", "buy_sol": 1.0, "net_buy_sol": 1.0,
        "creator_sell": False, "final_price_sol": 3e-8, "t_plus": 1,
    }
    result = observer.process_transaction(signal, [], "s1", 1, 1000)
    assert [item["lane"] for item in result["submitted"]] == ["D"]
    assert adapters["D"].entries["M1"]["signal_wallets"] == ["w1", "w2"]

    q, t = 30_000_000_000, 1_000_000_000_000_000
    buy_event = ("trade", {
        "mint": "M1", "virtual_sol_reserves": q, "virtual_token_reserves": t,
        "fee_bps": 0, "creator_fee_bps": 0,
    })
    tokens = (t * (0.1 * 1_000_000_000) / (q + 0.1 * 1_000_000_000)) / 1_000_000
    entry_price = 0.1 / tokens
    confirm = {
        "mint": "M1", "signature": "s2", "received_ms": 1011,
        "buyer_count": 0, "buy_sol": 0.0, "net_buy_sol": 0.0,
        "creator_sell": False, "final_price_sol": entry_price * 0.5,
        "final_virtual_sol_reserves_raw": 1_000_000_000,
        "final_virtual_token_reserves_raw": t,
        "fee_bps": 0, "creator_fee_bps": 0,
    }
    result = observer.process_transaction(confirm, [buy_event], "s2", 2, 1011)
    assert result["submitted"][0]["side"] == "sell"

    sell_event = ("trade", {
        "mint": "M1", "virtual_sol_reserves": 1_000_000_000,
        "virtual_token_reserves": t, "fee_bps": 0, "creator_fee_bps": 0,
    })
    neutral = {
        "mint": "M1", "signature": "s3", "received_ms": 1022,
        "buyer_count": 0, "buy_sol": 0.0, "net_buy_sol": 0.0,
        "creator_sell": False, "final_price_sol": entry_price * 0.5,
    }
    observer.process_transaction(neutral, [sell_event], "s3", 3, 1022)
    assert {"w1", "w2"}.issubset(adapters["D"].locked_wallets)

    reentry = {
        "mint": "M2", "signature": "s4", "received_ms": 1033,
        "buyer_count": 2, "buyer_wallets": ["w2", "w3"],
        "first_buyer_wallet": "w3", "buy_sol": 1.0, "net_buy_sol": 1.0,
        "creator_sell": False, "final_price_sol": 3e-8, "t_plus": 1,
    }
    result = observer.process_transaction(reentry, [], "s4", 4, 1033)
    assert not any(item["lane"] == "D" for item in result["submitted"])
    assert wallets["D"].pending is None


def test_adapter_does_not_resubmit_exit_while_sell_order_is_pending():
    from pumpbot.four_lane_adapters import LaneBAdapter

    adapters = adapters_noop()
    adapters["B"] = LaneBAdapter(stake=0.1, delay_ms=10, min_buyers=2, min_buy_sol=0.5)
    wallets = {lane: VirtualWallet(lane, 1, gas_quote=0) for lane in "ABCD"}
    observer = FourLanePaperObserver(adapters, wallets)

    signal = {
        "mint": "M", "signature": "s1", "received_ms": 1000,
        "buyer_count": 2, "first_buyer_wallet": "w1",
        "buyer_wallets": ["w1", "w2"], "buy_sol": 1.0,
        "net_buy_sol": 1.0, "creator_sell": False,
        "final_price_sol": 3e-8,
    }
    first = observer.process_transaction(signal, [], "s1", 1, 1000)
    assert len(first["submitted"]) == 1

    q, t = 30_000_000_000, 1_000_000_000_000_000
    tokens = (t * 0.1 * 1_000_000_000 / (q + 0.1 * 1_000_000_000)) / 1_000_000
    entry_price = 0.1 / tokens
    fill_buy = {
        "mint": "M", "signature": "s2", "received_ms": 1011,
        "buyer_count": 0, "buy_sol": 0.0, "net_buy_sol": 0.0,
        "creator_sell": False, "final_price_sol": entry_price,
    }
    observer.process_transaction(fill_buy, [("trade", {
        "mint": "M", "virtual_sol_reserves": q, "virtual_token_reserves": t,
        "fee_bps": 0, "creator_fee_bps": 0,
    })], "s2", 2, 1011)

    take_profit = {
        "mint": "M", "signature": "s3", "received_ms": 1022,
        "buyer_count": 0, "buy_sol": 0.0, "net_buy_sol": 0.0,
        "creator_sell": False, "final_price_sol": entry_price * 1.25,
        "final_virtual_sol_reserves_raw": 40_000_000_000,
        "final_virtual_token_reserves_raw": t,
        "fee_bps": 0, "creator_fee_bps": 0,
    }
    third = observer.process_transaction(take_profit, [], "s3", 3, 1022)
    assert len(third["submitted"]) == 1
    assert third["submitted"][0]["side"] == "sell"
    assert adapters["B"].entries["M"]["order_pending"] == "sell"

    repeated = observer.process_transaction(
        {**take_profit, "signature": "s4", "received_ms": 1033}, [], "s4", 4, 1033
    )
    assert repeated["submitted"] == []
    assert repeated["rejected"] == []
    assert adapters["B"].entries["M"]["order_pending"] == "sell"

    closed = observer.process_transaction(
        {**take_profit, "signature": "s5", "received_ms": 1044},
        [("trade", {
            "mint": "M", "virtual_sol_reserves": 40_000_000_000,
            "virtual_token_reserves": t, "fee_bps": 0, "creator_fee_bps": 0,
        })], "s5", 5, 1044
    )
    assert closed["execution"]["status"] == "applied"
    assert "M" not in adapters["B"].entries
    assert wallets["B"].position is None


def test_lane_a_two_buyers_enters_at_8_to_15pct_momentum():
    from pumpbot.four_lane_adapters import LaneAAdapter

    lane = LaneAAdapter(stake=0.01, delay_ms=10)
    base = {
        "mint": "MOMENTUM", "received_ms": 1000, "t_plus": 8,
        "buy_sol": 0.06, "sell_sol": 0.0, "net_buy_sol": 0.06,
        "creator_buy": False, "creator_sell": False,
    }
    first = {
        **base, "signature": "m1", "buyer_wallets": ["w1"],
        "first_event_price_sol": 1.0e-8, "final_price_sol": 1.02e-8,
    }
    second = {
        **base, "signature": "m2", "received_ms": 1200,
        "buyer_wallets": ["w2"],
        "first_event_price_sol": 1.03e-8, "final_price_sol": 1.12e-8,
    }
    assert lane(first) is None
    intents = list(lane(second) or [])
    assert len(intents) == 1
    assert intents[0].side == "buy"
    assert intents[0].trigger == "rolling_flow_1s_2buyers_8to15pct"
    assert lane.rolling_min_buyers == 2
    assert lane.rolling_min_move == 0.08
    assert lane.rolling_max_move == 0.15

    # The replay rejected the 1-8% expansion: do not enter before the
    # historically stronger 8% momentum threshold.
    early_lane = LaneAAdapter(stake=0.01, delay_ms=10)
    early_first = {**first, "mint": "TOO_EARLY"}
    early = {**second, "mint": "TOO_EARLY", "final_price_sol": 1.05e-8}
    assert early_lane(early_first) is None
    assert early_lane(early) is None



def test_shared_entry_window_blocks_new_entries_after_30_seconds_for_every_lane():
    def always_buy(lane):
        return lambda summary: [
            Intent(lane, summary["mint"], "buy", summary["received_ms"], 1, 1.0)
        ]

    adapters = {lane: always_buy(lane) for lane in "ABCD"}
    wallets = {lane: VirtualWallet(lane, 10, gas_quote=0) for lane in "ABCD"}
    observer = FourLanePaperObserver(adapters, wallets, entry_window_seconds=30)
    result = observer.process_transaction(
        {"mint":"M", "signature":"late", "received_ms":100, "t_plus":31},
        ev(), "late", 1, 100
    )
    assert result["submitted"] == []
    assert all(wallet.pending is None and wallet.position is None for wallet in wallets.values())


def test_lane_c_pending_confirmation_can_finish_just_after_entry_window():
    from pumpbot.four_lane_adapters import LaneCAdapter

    adapters = {
        "A": lambda _: None,
        "B": lambda _: None,
        "C": LaneCAdapter(stake=1.0, delay_ms=10, confirm_ms=1000),
        "D": lambda _: None,
    }
    wallets = {lane: VirtualWallet(lane, 10, gas_quote=0) for lane in "ABCD"}
    observer = FourLanePaperObserver(adapters, wallets, entry_window_seconds=30)
    signal = {
        "mint":"M", "signature":"signal", "received_ms":100, "slot":10,
        "t_plus":29, "buyer_count":2, "buy_sol":1.0, "net_buy_sol":0.8,
        "creator_sell":False, "final_price_sol":1e-8,
    }
    confirmation = {
        **signal, "signature":"confirm", "received_ms":200, "slot":11,
        "t_plus":31, "final_price_sol":1.06e-8,
    }
    first = observer.process_transaction(signal, ev(), "signal", 10, 100)
    assert first["submitted"] == []
    second = observer.process_transaction(confirmation, ev(), "confirm", 11, 200)
    assert [item["lane"] for item in second["submitted"]] == ["C"]



def test_legacy_observer_checkpoint_restores_with_runtime_entry_window():
    from pumpbot.four_lane_adapters import make_default_adapters
    wallets = {lane: VirtualWallet(lane, 10, gas_quote=0) for lane in "ABCD"}
    original = FourLanePaperObserver(make_default_adapters(), wallets)
    legacy = original.snapshot()
    legacy["schema_version"] = 3
    legacy.pop("entry_window_seconds")
    legacy.pop("diagnostics")

    restored = FourLanePaperObserver.from_snapshot(
        legacy, make_default_adapters(), entry_window_seconds=30
    )
    assert restored.entry_window_seconds == 30



def test_buy_fill_reconciles_actual_curve_tokens_and_cost_for_executable_exits():
    from pumpbot.four_lane_adapters import make_default_adapters

    adapters = make_default_adapters(
        stake=0.01, delay_ms=1, min_buyers=2, min_buy_sol=0.5, gas_quote=0.0001
    )
    wallets = {lane: VirtualWallet(lane, 10, gas_quote=0.0001) for lane in "ABCD"}
    observer = FourLanePaperObserver(adapters, wallets, entry_window_seconds=30)
    signal = {
        "mint": "M", "signature": "signal", "received_ms": 1000, "slot": 1,
        "t_plus": 1, "buyer_count": 2, "buyer_wallets": ["w1", "w2"],
        "first_buyer_wallet": "w1", "buy_sol": 1.0, "net_buy_sol": 1.0,
        "creator_sell": False, "final_price_sol": 1e-8,
    }
    signal_event = [("trade", {
        "mint": "M", "quote_reserves": 100_000_000_000,
        "token_reserves": 1_000_000_000, "fee_bps": 100,
    })]
    first = observer.process_transaction(signal, signal_event, "signal", 1, 1000)
    assert any(intent["lane"] == "B" for intent in first["submitted"])

    followup = {
        **signal, "signature": "followup", "received_ms": 1002, "slot": 2,
        "buyer_count": 1, "buyer_wallets": ["w1"], "buy_sol": 0.01,
        "net_buy_sol": 0.01,
        "final_virtual_sol_reserves_raw": 110_000_000_000,
        "final_virtual_token_reserves_raw": 1_000_000_000,
        "fee_bps": 0, "creator_fee_bps": 0,
    }
    followup_event = [("trade", {
        "mint": "M", "quote_reserves": 110_000_000_000,
        "token_reserves": 1_000_000_000, "fee_bps": 0,
    })]
    observer.process_transaction(followup, followup_event, "followup", 2, 1002)

    entry = observer.adapters["B"].entries["M"]
    assert entry["tokens"] > 0
    assert entry["cost_quote"] == pytest.approx(0.0101)


def test_adapter_checkpoint_restores_gas_quote_used_by_executable_exit_estimator():
    from pumpbot.four_lane_adapters import make_default_adapters

    adapters = make_default_adapters(gas_quote=0.000123)
    observer = make_observer(adapters)
    restored = FourLanePaperObserver.from_snapshot(observer.snapshot(), make_default_adapters())
    assert restored.adapters["A"].gas_quote == pytest.approx(0.000123)
    assert restored.adapters["B"].gas_quote == pytest.approx(0.000123)
    assert restored.adapters["C"].gas_quote == pytest.approx(0.000123)
    assert restored.adapters["D"].gas_quote == pytest.approx(0.000123)



def test_lane_c_uses_single_buyer_seed_but_requires_multi_buyer_confirmation():
    from pumpbot.four_lane_adapters import LaneCAdapter

    lane = LaneCAdapter(
        stake=0.01, delay_ms=10, confirm_ms=1000,
        min_signal_buyers=1, min_buyers=2, min_buy_sol=0.5, min_move=0.05,
    )
    signal = {
        "mint": "C-SEED", "signature": "seed", "received_ms": 1000,
        "slot": 10, "buyer_count": 1, "buyer_wallets": ["w1"],
        "buy_sol": 0.8, "net_buy_sol": 0.8, "creator_sell": False,
        "final_price_sol": 1e-8,
    }
    assert lane(signal) is None
    assert "C-SEED" in lane.pending

    confirmation = {
        **signal, "signature": "confirm", "received_ms": 1500, "slot": 11,
        "buyer_count": 2, "buyer_wallets": ["w1", "w2"],
        "buy_sol": 0.8, "net_buy_sol": 0.8, "final_price_sol": 1.06e-8,
    }
    intents = list(lane(confirmation) or [])
    assert len(intents) == 1
    assert intents[0].side == "buy"
    assert intents[0].trigger == "high_conviction_confirm"


def test_lane_c_timer_expires_unconfirmed_single_buyer_seed():
    from pumpbot.four_lane_adapters import LaneCAdapter

    adapters = adapters_noop()
    adapters["C"] = LaneCAdapter(
        stake=0.01, delay_ms=10, confirm_ms=100,
        min_signal_buyers=1, min_buyers=2, min_buy_sol=0.5,
    )
    observer = FourLanePaperObserver(
        adapters, {lane: VirtualWallet(lane, 10, gas_quote=0) for lane in "ABCD"},
        entry_window_seconds=30,
    )
    signal = {
        "mint": "C-SEED", "signature": "seed", "received_ms": 100,
        "slot": 1, "t_plus": 1, "buyer_count": 1, "buyer_wallets": ["w1"],
        "buy_sol": 0.8, "net_buy_sol": 0.8, "creator_sell": False,
        "final_price_sol": 1e-8,
    }
    observer.process_transaction(signal, ev(), "seed", 1, 100)
    assert "C-SEED" in adapters["C"].pending
    observer.timer_tick(201)
    assert "C-SEED" not in adapters["C"].pending

    late_confirmation = {
        **signal, "signature": "late-confirm", "received_ms": 202, "slot": 2,
        "buyer_count": 2, "buyer_wallets": ["w1", "w2"],
        "buy_sol": 0.8, "net_buy_sol": 0.8, "final_price_sol": 1.06e-8,
    }
    result = observer.process_transaction(
        late_confirmation, ev(), "late-confirm", 2, 202
    )
    assert not any(item["lane"] == "C" for item in result["submitted"])


def test_observer_counts_shared_window_blocks_and_persists_diagnostics():
    from pumpbot.four_lane_adapters import make_default_adapters

    observer = FourLanePaperObserver(
        make_default_adapters(),
        {lane: VirtualWallet(lane, 10, gas_quote=0) for lane in "ABCD"},
        entry_window_seconds=30,
    )
    result = observer.process_transaction(
        {"mint": "LATE", "signature": "late", "received_ms": 100,
         "slot": 1, "t_plus": 31},
        ev(), "late", 1, 100,
    )
    assert result["submitted"] == []
    for lane in "ABCD":
        assert observer.diagnostics[lane]["summaries_seen"] == 1
        assert observer.diagnostics[lane]["entry_window_blocked"] == 1
        assert observer.diagnostics[lane]["gate_rejections"] == {
            "shared_launch_window_closed": 1
        }

    restored = FourLanePaperObserver.from_snapshot(
        observer.snapshot(), make_default_adapters()
    )
    assert restored.diagnostics == observer.diagnostics


def test_lane_c_diagnostics_distinguish_seed_gate_from_confirmation_gate():
    from pumpbot.four_lane_adapters import make_default_adapters

    adapters = make_default_adapters()
    observer = FourLanePaperObserver(
        adapters, {lane: VirtualWallet(lane, 10, gas_quote=0) for lane in "ABCD"},
        entry_window_seconds=30,
    )
    seed = {
        "mint": "C-DIAG", "signature": "seed", "received_ms": 100,
        "slot": 1, "t_plus": 1, "buyer_count": 1,
        "buyer_wallets": ["w1"], "buy_sol": 0.1, "net_buy_sol": 0.1,
        "creator_sell": False, "final_price_sol": 1e-8,
    }
    observer.process_transaction(seed, ev(), "seed", 1, 100)
    assert observer.diagnostics["C"]["gate_rejections"] == {
        "seed_gross_buy_below_minimum": 1
    }

    # The failed seed is not pending. A later eligible seed is recorded and
    # the following transaction is classified at the confirmation stage.
    accepted_seed = {
        **seed, "signature": "seed2", "received_ms": 101, "slot": 2,
        "buy_sol": 0.8, "net_buy_sol": 0.8,
    }
    observer.process_transaction(accepted_seed, ev(), "seed2", 2, 101)
    assert observer.diagnostics["C"]["gate_rejections"][
        "seed_accepted_waiting_for_confirmation"
    ] == 1

    confirmation = {
        **accepted_seed, "signature": "confirm", "received_ms": 102, "slot": 3,
        "buyer_count": 2, "buyer_wallets": ["w1", "w2"],
        "buy_sol": 0.8, "net_buy_sol": 0.8, "final_price_sol": 1.02e-8,
    }
    observer.process_transaction(confirmation, ev(), "confirm", 3, 102)
    assert observer.diagnostics["C"]["gate_rejections"][
        "confirmation_price_move_below_minimum"
    ] == 1


def test_observer_checkpoint_schema_v4_migrates_without_diagnostics():
    from pumpbot.four_lane_adapters import make_default_adapters

    observer = FourLanePaperObserver(
        make_default_adapters(),
        {lane: VirtualWallet(lane, 10, gas_quote=0) for lane in "ABCD"},
        entry_window_seconds=30,
    )
    legacy = observer.snapshot()
    legacy["schema_version"] = 4
    legacy.pop("diagnostics")
    restored = FourLanePaperObserver.from_snapshot(
        legacy, make_default_adapters()
    )
    assert restored.entry_window_seconds == 30
    assert all(restored.diagnostics[lane]["summaries_seen"] == 0 for lane in "ABCD")


def test_lane_b_and_d_candidate_state_is_measured_as_nonconfirming():
    from pumpbot.four_lane_adapters import make_default_adapters

    adapters = make_default_adapters(
        stake=0.01, delay_ms=10, min_buyers=2, min_buy_sol=0.5
    )
    observer = FourLanePaperObserver(
        adapters, {lane: VirtualWallet(lane, 10, gas_quote=0) for lane in "ABCD"},
        entry_window_seconds=30,
    )
    one_buyer = {
        "mint": "ONE-BUYER", "signature": "one", "received_ms": 100,
        "slot": 1, "t_plus": 1, "buyer_count": 1,
        "buyer_wallets": ["w1"], "first_buyer_wallet": "w1",
        "buy_sol": 0.1, "net_buy_sol": 0.1, "creator_sell": False,
        "final_price_sol": 1e-8,
    }
    observer.process_transaction(one_buyer, ev(), "one", 1, 100)
    for lane in ("B", "D"):
        assert observer.diagnostics[lane]["gate_rejections"][
            "candidate_recorded_but_no_confirmation_path"
        ] == 1
        assert "ONE-BUYER" in adapters[lane].pending

    observer.timer_tick(3101)
    for lane in ("B", "D"):
        assert observer.diagnostics[lane]["gate_rejections"][
            "candidate_state_expired_without_confirmation_path"
        ] == 1
