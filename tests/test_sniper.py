import pytest
from pumpbot.config import Config
from pumpbot.sniper import Sniper


MINT = "2u2py6mMFuMs9GdxuWMB24WSDrKS9HAwuc3GSvrTpump"
CREATOR = "D9gQ6RhKEpnobPBUdWY5bPQt2p3zGk3iVz6ChpUi2ArA"
BUYER = "8h2Q6RhKEpnobPBUdWY5bPQt2p3zGk3iVz6ChpUi2ArB"
BUYER2 = "9h2Q6RhKEpnobPBUdWY5bPQt2p3zGk3iVz6ChpUi2ArC"


def make_sniper(tmp_path):
    cfg = Config(mode="paper", data_dir=str(tmp_path))
    return Sniper(cfg)


def create_event():
    return ("create", {
        "mint": MINT, "timestamp": 1000, "creator": CREATOR,
        "symbol": "TEST", "name": "Test token", "quote_mint": "SOL",
    })


def trade_event(ts, *, buy=True, price_mult=1.0, user=BUYER):
    return ("trade", {
        "mint": MINT, "timestamp": ts, "creator": CREATOR, "user": user,
        "is_buy": buy, "quote_mint": "SOL", "sol_amount": 1_000_000_000,
        "token_amount": 1_000_000, "virtual_sol_reserves": int(40e9 * price_mult),
        "virtual_token_reserves": 800_000_000_000_000, "fee_bps": 100,
    })


def test_stale_recovered_transaction_is_recorded_but_never_dispatched(tmp_path):
    bot = make_sniper(tmp_path)
    now = int(bot.started)
    create = dict(create_event()[1], timestamp=now)
    bot.on_events([("create", create)], "fresh-create", 1, bot.started)
    applied_before = bot.four_lane_observer.coordinator.applied_transactions

    stale = [
        dict(trade_event(now + 1, user=BUYER)[1], sol_amount=300_000_000),
        dict(trade_event(now + 1, user=BUYER2)[1], sol_amount=300_000_000),
    ]
    bot.on_events([("trade", event) for event in stale], "stale-signal", 2, bot.started + 10)

    assert bot.v2_lane.pending == {}
    assert bot.v2_lane.position is None
    assert bot.four_lane_observer.coordinator.applied_transactions == applied_before
    assert bot.stale_transaction_skips == 1
    stale_rows = bot.j.read_kind("sniper_stale_transactions")
    assert len(stale_rows) == 1
    assert stale_rows[0]["decision"] == "record_only_skip_strategy_dispatch"
    audit = bot.j.read_kind("sniper_four_lane_confirmed_audit")[-1]
    assert audit["decision"] == "canonical_audit_only_processed_feed_dispatch_is_authoritative"


def test_four_lane_wallet_converts_usd_stake_and_capital_to_sol(tmp_path):
    from pumpbot import sniper as sniper_module

    bot = make_sniper(tmp_path)
    assert bot.four_lane_observer.coordinator.wallets["A"].initial == pytest.approx(
        sniper_module.START_WALLET_USD / sniper_module.SOL_USD
    )
    assert bot.four_lane_observer.adapters["A"].stake == pytest.approx(
        sniper_module.STAKE_USD / sniper_module.SOL_USD
    )
    assert bot.four_lane_observer.adapters["A"].max_hold_ms == 10_000
    assert bot.four_lane_observer.adapters["B"].max_hold_ms == sniper_module.MAX_HOLD_SECONDS * 1000


def test_spot_sol_uses_virtual_curve_reserves():
    assert Sniper.spot_sol({"virtual_sol_reserves": 40_000_000_000,
                            "virtual_token_reserves": 800_000_000_000_000}) == 0.00000005




def test_sniper_tape_persists_curve_execution_metadata(tmp_path):
    bot = make_sniper(tmp_path)
    create = dict(create_event()[1], is_mayhem_mode=True, is_cashback_enabled=False)
    bot.on_events([("create", create)], "create-sig", 1, bot.started)
    trade = dict(
        trade_event(1001)[1],
        real_sol_reserves=30_000_000_000,
        real_token_reserves=700_000_000_000_000,
        fee=950_000,
        creator_fee_bps=30,
        creator_fee=300_000,
        buyback_bps=0,
        buyback_fee=0,
        cashback_bps=0,
        cashback=0,
        mayhem_mode=True,
        ix_name="buy_exact_quote_in_v3",
    )
    bot.on_events([("trade", trade)], "trade-sig", 2, bot.started + 1)
    launch = bot.j.read_kind("sniper_launches")[0]
    tape = bot.j.read_kind("sniper_tape")[0]
    assert launch["is_mayhem_mode"] is True
    assert launch["is_cashback_enabled"] is False
    assert tape["real_sol_reserves_raw"] == 30_000_000_000
    assert tape["real_token_reserves_raw"] == 700_000_000_000_000
    assert tape["fee_raw"] == 950_000 and tape["creator_fee_raw"] == 300_000
    assert tape["buyback_bps"] == 0 and tape["buyback_fee_raw"] == 0
    assert tape["mayhem_mode"] is True and tape["ix_name"] == "buy_exact_quote_in_v3"




def test_non_sol_launch_is_recorded_but_not_traded(tmp_path):
    bot = make_sniper(tmp_path)
    ev = dict(create_event()[1], quote_mint="EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGkGZwyTDt1v")
    bot.on_events([("create", ev)], "create-sig", 1, bot.started)
    bot.on_events([trade_event(1001)], "first-buy-sig", 2, bot.started + 1)
    assert bot.stats["creates"] == 1
    assert bot.stats["sol_launches"] == 0
    assert bot.stats["first_buy_signals"] == 0
    launches = bot.j.read_kind("sniper_launches")
    assert launches[0]["decision"] == "observe_only_non_sol_quote"





def test_transaction_summary_uses_final_event_price_and_distinct_wallets(tmp_path):
    from pumpbot.transaction_intel import build_transaction_summaries

    bot = make_sniper(tmp_path)
    bot.on_events([create_event()], "create-sig", 1, bot.started)
    events = [
        trade_event(1001, user=BUYER),
        trade_event(1001, user=BUYER2, price_mult=1.25),
    ]
    rows = build_transaction_summaries(events, bot.launches, "multi-buy-sig", 2)
    assert len(rows) == 1
    row = rows[0]
    assert row["buyer_count"] == 2
    assert row["buy_count"] == 2
    assert row["final_price_sol"] == bot.spot_sol(events[-1][1])
    assert row["intra_transaction_price_move"] == 0.25
    assert row["first_virtual_sol_reserves_raw"] == events[0][1]["virtual_sol_reserves"]
    assert row["final_virtual_sol_reserves_raw"] == events[-1][1]["virtual_sol_reserves"]




def test_high_conviction_lane_requires_signal_confirmation_then_later_execution(tmp_path):
    bot = make_sniper(tmp_path)
    bot.on_events([create_event()], "create-sig", 1, bot.started)

    signal = [
        dict(trade_event(1001, user=BUYER)[1], sol_amount=300_000_000),
        dict(trade_event(1001, user=BUYER2)[1], sol_amount=300_000_000),
    ]
    bot.on_events([("trade", x) for x in signal], "v2-signal", 2, bot.started + 1)
    assert bot.v2_lane.position is None
    assert bot.v2_lane.pending[MINT]["stage"] == "signal"

    confirmation = [
        dict(trade_event(1002, user=BUYER, price_mult=1.0)[1], sol_amount=300_000_000),
        dict(trade_event(1002, user=BUYER2, price_mult=1.10)[1], sol_amount=300_000_000),
    ]
    bot.on_events([("trade", x) for x in confirmation], "v2-confirmation", 3, bot.started + 2)
    assert bot.v2_lane.position is None
    assert bot.v2_lane.pending[MINT]["stage"] == "confirmed"

    execution = [trade_event(1003, user=BUYER, price_mult=1.20)]
    bot.on_events(execution, "v2-execution", 4, bot.started + 3)
    pos = bot.v2_lane.position
    assert pos is not None
    assert pos["entry_signature"] == "v2-execution"
    assert pos["signal_signature"] == "v2-signal"
    assert pos["confirmation_signature"] == "v2-confirmation"
    assert pos["entry_sequence"] > pos["confirmation_sequence"] > pos["signal_sequence"]
    assert pos["entry_price_sol"] == bot.spot_sol(execution[0][1])




def test_high_conviction_lane_rejects_weak_confirmation_momentum(tmp_path):
    bot = make_sniper(tmp_path)
    bot.on_events([create_event()], "create-sig", 1, bot.started)
    bot.on_events([
        trade_event(1001, user=BUYER),
        trade_event(1001, user=BUYER2),
    ], "v2-signal", 2, bot.started + 1)
    bot.on_events([
        trade_event(1002, user=BUYER, price_mult=1.0),
        trade_event(1002, user=BUYER2, price_mult=1.01),
    ], "v2-weak-confirmation", 3, bot.started + 2)

    assert MINT not in bot.v2_lane.pending
    assert bot.v2_lane.position is None
    decisions = bot.j.read_kind("sniper_v2_decisions")
    rejected = [x for x in decisions if x["decision"] == "rejected_confirmation_quality"]
    assert len(rejected) == 1
    assert "confirmation_momentum_too_weak" in rejected[0]["reasons"]




def test_high_conviction_lane_uses_conservative_entry_and_exit_marks(tmp_path):
    bot = make_sniper(tmp_path)
    bot.on_events([create_event()], "create-sig", 1, bot.started)
    bot.on_events([
        ("trade", dict(trade_event(1001, user=BUYER)[1], sol_amount=300_000_000)),
        ("trade", dict(trade_event(1001, user=BUYER2)[1], sol_amount=300_000_000)),
    ], "v2-signal", 2, bot.started + 1)
    bot.on_events([
        ("trade", dict(trade_event(1002, user=BUYER, price_mult=1.0)[1], sol_amount=300_000_000)),
        ("trade", dict(trade_event(1002, user=BUYER2, price_mult=1.10)[1], sol_amount=300_000_000)),
    ], "v2-confirmation", 3, bot.started + 2)
    entry_events = [
        trade_event(1003, user=BUYER, price_mult=1.20),
        trade_event(1003, user=BUYER2, price_mult=1.30),
    ]
    bot.on_events(entry_events, "v2-execution", 4, bot.started + 3)
    expected_entry = max(bot.spot_sol(x[1]) for x in entry_events)
    assert bot.v2_lane.position["entry_price_sol"] == expected_entry

    exit_events = [
        trade_event(1004, buy=False, user=BUYER, price_mult=1.70),
        trade_event(1004, buy=False, user=BUYER2, price_mult=1.60),
    ]
    bot.on_events(exit_events, "v2-exit", 5, bot.started + 4)
    trades = bot.j.read_kind("sniper_v2_trades")
    expected_exit = min(bot.spot_sol(x[1]) for x in exit_events)
    assert len(trades) == 1
    assert trades[0]["exit_price_sol"] == expected_exit
    assert trades[0]["exit_price_basis"] == "min_first_and_final_event_price"




def test_high_conviction_lane_requires_positive_flow_on_execution_transaction(tmp_path):
    bot = make_sniper(tmp_path)
    bot.on_events([create_event()], "create-sig", 1, bot.started)
    bot.on_events([trade_event(1001, user=BUYER), trade_event(1001, user=BUYER2)],
                  "v2-signal", 2, bot.started + 1)
    bot.on_events([
        ("trade", dict(trade_event(1002, user=BUYER, price_mult=1.0)[1], sol_amount=300_000_000)),
        ("trade", dict(trade_event(1002, user=BUYER2, price_mult=1.10)[1], sol_amount=300_000_000)),
    ], "v2-confirmation", 3, bot.started + 2)
    bot.on_events([trade_event(1003, buy=False, user=BUYER)], "v2-execution-sell", 4, bot.started + 3)
    assert bot.v2_lane.position is None
    decisions = bot.j.read_kind("sniper_v2_decisions")
    assert any(x["decision"] == "rejected_execution_flow" for x in decisions)




def test_high_conviction_lane_timer_exit_records_stale_quote_age(tmp_path):
    bot = make_sniper(tmp_path)
    bot.on_events([create_event()], "create-sig", 1, bot.started)
    bot.on_events([
        ("trade", dict(trade_event(1001, user=BUYER)[1], sol_amount=300_000_000)),
        ("trade", dict(trade_event(1001, user=BUYER2)[1], sol_amount=300_000_000)),
    ], "v2-signal", 2, bot.started + 1)
    bot.on_events([
        ("trade", dict(trade_event(1002, user=BUYER, price_mult=1.0)[1], sol_amount=300_000_000)),
        ("trade", dict(trade_event(1002, user=BUYER2, price_mult=1.10)[1], sol_amount=300_000_000)),
    ], "v2-confirmation", 3, bot.started + 2)
    bot.on_events([trade_event(1003, user=BUYER, price_mult=1.20)], "v2-execution", 4, bot.started + 3)
    bot.v2_lane.timer_tick(1033)
    trades = bot.j.read_kind("sniper_v2_trades")
    assert len(trades) == 1
    assert trades[0]["exit_reason"] == "time_cap_timer"
    assert trades[0]["exit_price_stale_seconds"] == 30





def test_transaction_capture_records_feed_latency_and_observation_sequence(tmp_path):
    bot = make_sniper(tmp_path)
    bot.on_events([create_event()], "create-sig", 1, bot.started)
    bot.on_events([
        ("trade", trade_event(1001, user=BUYER)[1]),
        ("trade", trade_event(1001, user=BUYER2)[1]),
    ], "latency-sig", 2, 1001.375)

    rows = bot.j.read_kind("sniper_transactions")
    assert len(rows) == 1
    assert rows[0]["feed_latency_seconds"] == 0.375
    assert rows[0]["observed_at_epoch"] == 1001.375
    assert rows[0]["observation_sequence"] > 0





def test_selected_dispatcher_does_not_activate_legacy_lanes(tmp_path):
    bot = make_sniper(tmp_path)
    bot.on_events([create_event()], "create-sig", 1, bot.started)
    signal = [
        dict(trade_event(1001, user=BUYER)[1], sol_amount=300_000_000),
        dict(trade_event(1001, user=BUYER2)[1], sol_amount=300_000_000),
    ]
    bot.on_events([("trade", x) for x in signal], "dispatch-signal", 2, bot.started + 1)
    assert bot.v2_lane.pending[MINT]["stage"] == "signal"
    assert bot.tx_lane.pending == {}
    assert bot.v3_lane.pending == {}
    assert bot.cluster_pending == {}


def test_sniper_restores_selected_lane_pending_signal(tmp_path):
    cfg = Config(mode="paper", data_dir=str(tmp_path))
    bot = Sniper(cfg)
    bot.on_events([create_event()], "create-sig", 1, bot.started)
    signal = [
        dict(trade_event(1001, user=BUYER)[1], sol_amount=300_000_000),
        dict(trade_event(1001, user=BUYER2)[1], sol_amount=300_000_000),
    ]
    bot.on_events([("trade", x) for x in signal], "restore-signal", 2, bot.started + 1)
    restored = Sniper(cfg)
    assert MINT in restored.launches
    assert MINT in restored.v2_lane.pending
    assert restored.v2_lane.pending[MINT]["signal_signature"] == "restore-signal"
    assert restored.v2_lane.pending[MINT]["stage"] == "signal"


def test_recovered_launch_is_kept_when_chain_creation_was_inside_discovery_hour(tmp_path):
    bot = make_sniper(tmp_path)
    chain_created_at = int(bot.started + 60)
    callback_received_at = bot.started + 3700
    recovered_create = dict(create_event()[1], timestamp=chain_created_at)
    bot.on_events([("create", recovered_create)], "late-recovered-create", 100, callback_received_at)

    assert MINT in bot.launches
    launches = bot.j.read_kind("sniper_launches")
    assert len(launches) == 1
    assert launches[0]["created_at"] == chain_created_at
    assert launches[0]["decision"] == "watching"


def test_confirmed_recovery_delay_gates_strategy_even_when_websocket_arrival_was_fresh(tmp_path):
    bot = make_sniper(tmp_path)
    now = int(bot.started)
    create = dict(create_event()[1], timestamp=now)
    bot.on_events([("create", create)], "fresh-create", 1, bot.started)

    stale = [
        dict(trade_event(now + 1, user=BUYER)[1], sol_amount=300_000_000),
        dict(trade_event(now + 1, user=BUYER2)[1], sol_amount=300_000_000),
    ]
    applied_before = bot.four_lane_observer.coordinator.applied_transactions
    bot.on_events(
        [("trade", event) for event in stale],
        "delayed-confirmed-signal",
        2,
        now + 1,
        recovery_metadata={
            "confirmed_at_ms": (now + 10) * 1000,
            "was_observed_processed": True,
        },
    )

    assert bot.four_lane_observer.coordinator.applied_transactions == applied_before
    assert bot.v2_lane.pending == {}
    assert bot.stale_transaction_skips == 1
    stale_row = bot.j.read_kind("sniper_stale_transactions")[-1]
    assert stale_row["source_feed_age_seconds"] == pytest.approx(0.0, abs=0.01)
    assert stale_row["feed_age_seconds"] == pytest.approx(9.0, abs=0.01)

    summary = bot.j.read_kind("sniper_transactions")[-1]
    assert summary["feed_latency_seconds"] == pytest.approx(0.0, abs=0.01)
    assert summary["processing_latency_seconds"] == pytest.approx(9.0, abs=0.01)
    assert summary["observed_at_epoch"] == pytest.approx(now + 10, abs=0.01)

def test_four_lane_wallet_uses_half_round_trip_gas_budget_per_side(tmp_path):
    from pumpbot import sniper as sniper_module
    bot = make_sniper(tmp_path)
    wallet = bot.four_lane_observer.coordinator.wallets["A"]
    expected_round_trip_sol = sniper_module.ROUND_TRIP_GAS_USD / sniper_module.SOL_USD
    assert wallet.gas_quote * 2 == pytest.approx(expected_round_trip_sol)



def test_processed_websocket_feed_dispatches_timely_trade_without_waiting_for_recovery(tmp_path):
    bot = make_sniper(tmp_path)
    now = int(bot.started)
    create = dict(create_event()[1], timestamp=now)
    bot.on_processed_events([("create", create)], "processed-create", 1, bot.started)

    signal = [
        dict(trade_event(now + 1, user=BUYER)[1], sol_amount=300_000_000),
        dict(trade_event(now + 1, user=BUYER2, price_mult=1.02)[1], sol_amount=300_000_000),
    ]
    result = bot.on_processed_events(
        [("trade", event) for event in signal],
        "processed-signal", 2, bot.started + 1.5, "test-websocket",
    )

    assert result["execution"]["status"] == "applied"
    assert result["summaries_processed"] == 1
    assert {item["lane"] for item in result["submitted"]} >= {"B", "D"}
    dispatch = bot.j.read_kind("sniper_four_lane_dispatch")[-1]
    assert dispatch["source_mode"] == "processed_websocket"
    assert dispatch["source_endpoint"] == "test-websocket"
    assert dispatch["execution_status"] == "applied"
    assert dispatch["feed_age_seconds"] <= 3.0
    processed_events = bot.j.read_kind("sniper_processed_events")
    assert processed_events[-1]["signature"] == "processed-signal"
    assert MINT in processed_events[-1]["eligible_mints"]
    assert len(processed_events[-1]["events"]) == 2


def test_processed_feed_rejects_stale_and_out_of_order_without_poisoning_observer(tmp_path):
    bot = make_sniper(tmp_path)
    now = int(bot.started)
    create = dict(create_event()[1], timestamp=now)
    bot.on_processed_events([("create", create)], "processed-create", 1, bot.started)
    applied_after_create = bot.four_lane_observer.coordinator.applied_transactions

    stale = [dict(trade_event(now + 1)[1], sol_amount=600_000_000)]
    bot.on_processed_events(
        [("trade", event) for event in stale],
        "processed-stale", 2, bot.started + 10,
    )
    assert bot.four_lane_observer.coordinator.applied_transactions == applied_after_create
    assert bot.processed_feed_stale_skips == 1

    fresh = [dict(trade_event(now + 10)[1], sol_amount=600_000_000)]
    bot.on_processed_events(
        [("trade", event) for event in fresh],
        "processed-fresh", 4, bot.started + 11,
    )
    applied_after_fresh = bot.four_lane_observer.coordinator.applied_transactions
    assert applied_after_fresh == applied_after_create + 1

    bot.on_processed_events(
        [("trade", event) for event in fresh],
        "processed-old-slot", 3, bot.started + 12,
    )
    assert bot.processed_feed_out_of_order_skips == 1
    assert bot.four_lane_observer.coordinator.applied_transactions == applied_after_fresh
    assert not bot.four_lane_observer.poisoned
