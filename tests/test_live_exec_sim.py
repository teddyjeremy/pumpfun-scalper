from pumpbot.live_exec_sim import Intent, VirtualWallet, JSONL

def ev(mint="M",q=100,t=1000):
    return {"mint":mint,"quote_reserves":q,"token_reserves":t,"fee_bps":100,"creator_fee_bps":50}

def test_no_fill_before_delay_or_wrong_mint():
    w=VirtualWallet("A",10); i=Intent("A","M","buy",1000,500,1)
    assert w.submit(i)
    assert w.event(ev("X"),1500,1) is None
    assert w.event(ev(),1499,1) is None
    assert w.event(ev(),1500,1)

def test_entry_exit_lifecycle_costs_and_profit():
    w=VirtualWallet("A",10,gas_quote=.001)
    assert w.submit(Intent("A","M","buy",1000,100,1))
    buy=w.event(ev(),1100,10,"sig1")
    assert buy["side"]=="buy" and buy["token_amount"]>0
    assert w.position
    assert w.submit(Intent("A","M","sell",2000,100,0))
    sell=w.event(ev(q=120,t=1000),2100,11,"sig2")
    assert sell["side"]=="sell" and sell["gas_quote"]==.001
    assert "pnl_quote" in sell and not w.position and w.closed==1
    assert w.summary()["wins"] in (0,1)

def test_expiry_clears_pending_even_before_delay_window():
    w=VirtualWallet("A",10)
    w.submit(Intent("A","M","buy",1000,100,1,expires_ms=500))
    assert w.event(ev(),1601,2)["status"]=="expired"
    assert w.pending is None

def test_expiry_does_not_trigger_early():
    w=VirtualWallet("A",10)
    w.submit(Intent("A","M","buy",1000,100,1,expires_ms=500))
    assert w.event(ev(),1050,2) is None
    assert w.pending is not None

def test_invalid_intent_and_fee_rejection():
    w=VirtualWallet("A",10)
    assert not w.submit(Intent("A","M","buy",1000,-1,1))
    w.submit(Intent("A","M","buy",1000,0,1))
    result=w.event({"mint":"M","quote_reserves":1,"token_reserves":1,"fee_bps":10000},1000,1)
    assert result["status"]=="rejected" and w.pending is None

def test_jsonl_writes_actual_newline(tmp_path):
    path=tmp_path/"events.jsonl"
    writer=JSONL(str(path))
    writer.write({"x":1}); writer.write({"x":2})
    assert path.read_text().splitlines()==['{"x": 1}','{"x": 2}']


def test_wallet_state_restores_open_position_and_pending_order(tmp_path):
    path=tmp_path/"wallet.json"
    w=VirtualWallet("A",10,gas_quote=.001)
    assert w.submit(Intent("A","M","buy",1000,100,1))
    buy=w.event(ev(),1100,10,"sig1")
    w.submit(Intent("A","M","sell",1200,100,0))
    w.save_state(str(path))
    restored=VirtualWallet.load_state(str(path))
    assert restored.summary()==w.summary()
    assert restored.pending.side=="sell"
    assert restored.position["mint"]=="M"
    sell=restored.event(ev(q=120,t=1000),1300,11,"sig2")
    assert sell["side"]=="sell"
    assert restored.closed==1


def test_wallet_state_roundtrip_after_closed_trade(tmp_path):
    path=tmp_path/"wallet.json"
    w=VirtualWallet("A",10,gas_quote=.001)
    w.submit(Intent("A","M","buy",1000,100,1))
    w.event(ev(),1100,10,"sig1")
    w.submit(Intent("A","M","sell",1200,100,0))
    w.event(ev(q=120,t=1000),1300,11,"sig2")
    w.save_state(str(path))
    restored=VirtualWallet.load_state(str(path))
    assert restored.summary()==w.summary()
    assert restored.position is None
    assert restored.closed==1


def test_wallet_snapshot_rejects_unknown_schema():
    import pytest
    with pytest.raises(ValueError):
        VirtualWallet.from_snapshot({"schema_version":999})


def test_wallet_state_atomic_save_is_valid_json(tmp_path):
    import json
    path=tmp_path/"wallet.json"
    w=VirtualWallet("A",10)
    w.save_state(str(path))
    assert json.loads(path.read_text())["schema_version"]==1
    assert not (tmp_path/"wallet.json.tmp").exists()


def test_wallet_snapshot_rejects_malformed_position_and_pending(tmp_path):
    import pytest
    w=VirtualWallet("A",10)
    base=w.snapshot()
    base["position"]={"mint":"M","tokens":float("nan"),"cost":1,"entry_price":1,"entry_ms":0}
    with pytest.raises(ValueError):
        VirtualWallet.from_snapshot(base)
    base=w.snapshot()
    base["pending"]={"lane":"A","mint":"M","side":"buy","created_ms":1,"delay_ms":0,"amount_quote":1,"trigger":"signal","expires_ms":3,"extra":"unexpected"}
    with pytest.raises(ValueError):
        VirtualWallet.from_snapshot(base)


def test_wallet_snapshot_rejects_position_pending_side_inconsistency():
    import pytest
    w=VirtualWallet("A",10)
    state=w.snapshot()
    state["pending"]={"lane":"A","mint":"M","side":"sell","created_ms":1,"delay_ms":0,"amount_quote":1,"trigger":"signal","expires_ms":3}
    with pytest.raises(ValueError):
        VirtualWallet.from_snapshot(state)


def test_wallet_snapshot_rejects_invalid_history_records():
    import pytest
    state=VirtualWallet("A",10).snapshot()
    state["fills"]=[42]
    with pytest.raises(ValueError):
        VirtualWallet.from_snapshot(state)


def test_order_ledger_records_pending_fill_and_terminal_status():
    w=VirtualWallet("A",10)
    assert w.submit(Intent("A","M","buy",1000,100,1))
    assert w.orders[-1]["status"]=="pending"
    buy=w.event(ev(),1100,10,"sig1")
    assert buy["status"]=="filled"
    assert w.orders[-1]["status"]=="filled"
    assert w.orders[-1]["resolved_ms"]==1100


def test_order_ledger_records_expiry_and_rejection():
    w=VirtualWallet("A",10)
    w.submit(Intent("A","M","buy",1000,100,1,expires_ms=100))
    assert w.event(ev(),1201,10)["status"]=="expired"
    assert w.orders[-1]["status"]=="expired"
    w.submit(Intent("A","M","buy",1300,0,100))
    assert w.event(ev(),1300,11)["status"]=="rejected"
    assert w.orders[-1]["status"]=="rejected"


def test_snapshot_rejects_pending_order_ledger_mismatch():
    import pytest
    state=VirtualWallet("A",10).snapshot()
    state["orders"]=[{"status":"pending"}]
    with pytest.raises(ValueError): VirtualWallet.from_snapshot(state)


def test_snapshot_rejects_unknown_fields():
    import pytest
    state=VirtualWallet("A",10).snapshot()
    state["unexpected"]=1
    with pytest.raises(ValueError): VirtualWallet.from_snapshot(state)


def test_pumpfun_raw_reserves_are_normalized_to_sol_and_whole_tokens():
    # Real Pump.fun reserve scales: lamports and 1e-6 token base units.
    q = 30_000_000_000
    token_reserves = 1_000_000_000_000_000
    wallet = VirtualWallet("A", 1.0, gas_quote=0.00002)
    assert wallet.submit(Intent("A", "M", "buy", 1_000, 1, 0.01))
    buy = wallet.event({
        "mint": "M",
        "virtual_sol_reserves": q,
        "virtual_token_reserves": token_reserves,
        "fee_bps": 95,
        "creator_fee_bps": 30,
    }, 1_001, 10, "buy-signature")

    spot_before = (q / 1_000_000_000) / (token_reserves / 1_000_000)
    assert buy["side"] == "buy"
    assert 0 < buy["token_amount"] < token_reserves / 1_000_000
    # A 0.01 SOL buy should be close to the reserve spot price, not 1,000x away.
    assert 0.99 * spot_before < buy["price"] < 1.02 * spot_before
    assert buy["price"] == buy["quote_amount"] / buy["token_amount"]

    # Continue the same constant-product curve after the buy.
    net_input = 0.01 * 1_000_000_000 * (1 - 0.0125)
    q_after = q + net_input
    t_after = token_reserves - buy["token_amount"] * 1_000_000
    assert wallet.submit(Intent("A", "M", "sell", 2_000, 1, 0))
    sell = wallet.event({
        "mint": "M",
        "virtual_sol_reserves": q_after,
        "virtual_token_reserves": t_after,
        "fee_bps": 95,
        "creator_fee_bps": 30,
    }, 2_001, 11, "sell-signature")
    assert sell["side"] == "sell"
    assert sell["quote_amount"] > 0
    assert wallet.closed == 1


def test_paper_fill_requires_a_later_slot_and_post_eligibility_chain_time():
    wallet = VirtualWallet("A", 10)
    intent = Intent("A", "M", "buy", 10_000, 1_000, 1, created_slot=50)
    assert wallet.submit(intent)
    # Same-slot transactions are already part of the confirmed block we observed.
    assert wallet.event({**ev(), "timestamp": 20}, 12_000, 50, "same-slot") is None
    # A later slot that was mined before the order became eligible is also not fillable.
    assert wallet.event({**ev(), "timestamp": 10}, 12_000, 51, "backdated") is None
    # Only a later slot whose chain timestamp follows the eligibility time can fill.
    filled = wallet.event({**ev(), "timestamp": 11}, 12_000, 52, "future-slot")
    assert filled and filled["status"] == "filled"


def test_wallet_records_nonfill_reasons_without_changing_fill_rules():
    wallet = VirtualWallet("A", 10)
    assert wallet.submit(Intent("A", "M", "buy", 10_000, 1_000, 1, created_slot=50))
    assert wallet.event({**ev(), "timestamp": 10}, 12_000, 51, "backdated") is None
    assert wallet.orders[-1]["non_fill_rejections"]["chain_timestamp_before_eligibility"] == 1
    assert wallet.orders[-1]["last_non_fill"]["signature"] == "backdated"
    filled = wallet.event({**ev(), "timestamp": 11}, 12_000, 52, "eligible")
    assert filled["status"] == "filled"


def test_coordinator_ignores_non_trade_events_for_virtual_fills():
    from pumpbot.forward_paper_exec import ForwardPaperExecutionCoordinator
    wallet = VirtualWallet("A", 10)
    coordinator = ForwardPaperExecutionCoordinator({"A": wallet})
    assert wallet.submit(Intent("A", "M", "buy", 1_000, 1, 1, created_slot=1))
    result = coordinator.process_transaction([
        ("create", {**ev(), "timestamp": 2}),
    ], "create-sig", 2, 2_000)
    assert result["status"] == "applied"
    assert wallet.pending is not None
    assert not wallet.fills
