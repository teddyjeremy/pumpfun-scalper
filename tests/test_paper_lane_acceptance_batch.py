"""Consolidated acceptance tests for the isolated, causal paper execution lanes."""
from pumpbot.live_exec_sim import Intent, VirtualWallet
from pumpbot.forward_paper_exec import ForwardPaperExecutionCoordinator


def market_event(mint="M", q=100.0, t=1000.0, fee=100, creator_fee=25):
    return {"mint": mint, "quote_reserves": q, "token_reserves": t,
            "fee_bps": fee, "creator_fee_bps": creator_fee}


def test_multi_lane_entry_exit_accounting_isolation_and_restart():
    a = VirtualWallet("lane-a", 10.0, gas_quote=0.001)
    b = VirtualWallet("lane-b", 10.0, gas_quote=0.002)
    coordinator = ForwardPaperExecutionCoordinator({"lane-a": a, "lane-b": b})
    assert coordinator.submit(Intent("lane-a", "M", "buy", 1000, 0, 1.0))
    assert coordinator.submit(Intent("lane-b", "M", "buy", 1000, 0, 2.0))

    entry = coordinator.process_transaction([("trade", market_event())], "entry-1", 10, 1000)
    assert entry["status"] == "applied"
    assert a.position and b.position
    assert a.position["cost"] == 1.001
    assert b.position["cost"] == 2.002
    assert a.position["tokens"] != b.position["tokens"]
    assert a.balance == 10.0 - 1.0 - 0.001
    assert b.balance == 10.0 - 2.0 - 0.002

    # Snapshot/reopen retains isolated positions and transaction idempotency.
    restored = ForwardPaperExecutionCoordinator.from_snapshot(coordinator.snapshot())
    assert restored.wallets["lane-a"].position == a.position
    assert restored.wallets["lane-b"].position == b.position
    assert restored.process_transaction([("trade", market_event())], "entry-1", 10, 1000)["status"] == "duplicate"

    ra, rb = restored.wallets["lane-a"], restored.wallets["lane-b"]
    assert restored.submit(Intent("lane-a", "M", "sell", 2000, 0, 0.0))
    assert restored.submit(Intent("lane-b", "M", "sell", 2000, 0, 0.0))
    exit_result = restored.process_transaction([("trade", market_event(q=130, t=1000))], "exit-1", 11, 2000)
    assert exit_result["status"] == "applied"
    assert not ra.position and not rb.position
    assert ra.closed == rb.closed == 1
    assert len(ra.fills) == len(rb.fills) == 2
    assert ra.fills[-1]["fees_quote"] > 0 and rb.fills[-1]["fees_quote"] > 0
    assert ra.fills[-1]["gas_quote"] == 0.001
    assert rb.fills[-1]["gas_quote"] == 0.002
    assert ra.balance != rb.balance
    assert ra.orders[-1]["status"] == rb.orders[-1]["status"] == "filled"


def test_paper_lane_expiry_insufficient_funds_and_fee_rejection():
    wallet = VirtualWallet("limited", 0.5, gas_quote=0.01)
    assert wallet.submit(Intent("limited", "M", "buy", 100, 0, 1.0))
    result = wallet.event(market_event(), 100, 1, "reject-funds")
    assert result["status"] == "rejected"
    assert result["reason"] == "insufficient_virtual_balance"
    assert wallet.position is None and wallet.pending is None
    assert wallet.orders[-1]["status"] == "rejected"

    assert wallet.submit(Intent("limited", "N", "buy", 200, 100, 0.1, expires_ms=50))
    expired = wallet.event(market_event("N"), 351, 2, "expire")
    assert expired["status"] == "expired"
    assert wallet.position is None and wallet.pending is None
    assert wallet.orders[-1]["status"] == "expired"

    assert wallet.submit(Intent("limited", "P", "buy", 400, 0, 0.1))
    invalid_fee = wallet.event(market_event("P", fee=10000), 400, 3, "invalid-fee")
    assert invalid_fee["status"] == "rejected"
    assert invalid_fee["reason"] == "invalid_fee_rate"
    assert wallet.orders[-1]["status"] == "rejected"
    assert wallet.position is None


def test_signature_duplicate_and_conflict_do_not_mutate_lane_twice():
    wallet = VirtualWallet("only", 10)
    adapter = ForwardPaperExecutionCoordinator({"only": wallet})
    adapter.submit(Intent("only", "M", "buy", 10, 0, 1))
    first = adapter.process_transaction([("trade", market_event())], "same", 1, 10)
    balance_after = wallet.balance
    duplicate = adapter.process_transaction([("trade", market_event())], "same", 1, 11)
    conflict = adapter.process_transaction([("trade", market_event(q=110))], "same", 1, 12)
    assert first["status"] == "applied"
    assert duplicate["status"] == "duplicate"
    assert conflict["status"] == "conflict"
    assert wallet.balance == balance_after
    assert adapter.applied_transactions == 1
    assert adapter.duplicate_transactions == 2
    assert adapter.conflicts == 1
