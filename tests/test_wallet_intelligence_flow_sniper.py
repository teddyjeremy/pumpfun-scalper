import pytest

from pumpbot.wallet_intelligence_flow_sniper import (
    WalletIntelligence, WalletIntelligenceFlowSniper,
)


def tx(mint, sig, slot, ts, *, buyers=("a", "b"), buy=1.0, net=1.0,
       creator_sell=False, price=1.0, move=0.06, vsol=2_000_000_000,
       vtoken=1_000_000_000, buy_count=1):
    return {
        "mint": mint, "signature": sig, "slot": slot, "timestamp": ts,
        "buyer_wallets": list(buyers), "buyer_count": len(buyers),
        "buy_sol": buy, "net_buy_sol": net, "buy_count": buy_count,
        "creator_sell": creator_sell, "final_price_sol": price,
        "intra_transaction_price_move": move,
        "final_virtual_sol_reserves_raw": vsol,
        "final_virtual_token_reserves_raw": vtoken,
        "wallet_buy_sol": {w: buy / max(1, len(buyers)) for w in buyers},
    }


def test_wallet_outcomes_are_hidden_until_matured_and_persist(tmp_path):
    path = tmp_path / "wallets.sqlite"
    ledger = WalletIntelligence(path)
    assert ledger.add_matured_outcome("w", "m1", horizon_s=60,
                                      entry_ts=100, matured_ts=160, return_pct=0.2)
    assert not ledger.add_matured_outcome("w", "m1", horizon_s=60,
                                          entry_ts=100, matured_ts=160, return_pct=0.2)
    assert ledger.profile("w", as_of=159).matured_outcomes == 0
    assert ledger.profile("w", as_of=160).matured_outcomes == 1
    reopened = WalletIntelligence(path)
    assert reopened.profile("w", as_of=200).matured_outcomes == 1


def test_unknown_wallets_are_neutral_and_flow_sequence_reaches_entry_candidate(tmp_path):
    ledger = WalletIntelligence(tmp_path / "wallets.sqlite")
    bot = WalletIntelligenceFlowSniper(ledger, min_reserve_sol=0.5, stake_sol=0.01)
    assert bot.on_transaction(tx("mint", "s1", 10, 100))["decision"] == "signal"
    assert bot.on_transaction(tx("mint", "s2", 11, 101))["decision"] == "confirmed"
    result = bot.on_transaction(tx("mint", "s3", 12, 102, buy=1.2)) 
    assert result["decision"] == "paper_entry_candidate"
    assert bot.position["execution_signature"] == "s3"


def test_creator_sell_and_shallow_or_invalid_curve_fail_closed(tmp_path):
    ledger = WalletIntelligence(tmp_path / "wallets.sqlite")
    bot = WalletIntelligenceFlowSniper(ledger, min_reserve_sol=0.5, stake_sol=0.01)
    assert bot.on_transaction(tx("a", "a1", 1, 100, creator_sell=True))["reason"] == "creator_selling"
    assert bot.on_transaction(tx("b", "b1", 2, 101, vsol=100))["reason"] == "curve_reserve_depth_below_minimum"
    assert bot.on_transaction(tx("c", "c1", 3, 102, vtoken=0))["reason"] == "curve_reserves_missing"


def test_repeated_negative_wallet_history_rejects_dominant_negative_flow(tmp_path):
    ledger = WalletIntelligence(tmp_path / "wallets.sqlite")
    for i in range(5):
        ledger.add_matured_outcome("bad", f"old{i}", horizon_s=60,
                                   entry_ts=100+i*100, matured_ts=160+i*100,
                                   return_pct=-0.2)
    bot = WalletIntelligenceFlowSniper(ledger, min_reserve_sol=0.5, stake_sol=0.01)
    row = tx("mint", "s1", 10, 1000, buyers=("bad", "new"), buy=2.0)
    row["wallet_buy_sol"] = {"bad": 1.5, "new": 0.5}
    result = bot.on_transaction(row)
    assert result["decision"] == "reject"
    assert result["reason"] == "negative_wallet_cohort_dominates"


def test_same_slot_cannot_confirm(tmp_path):
    ledger = WalletIntelligence(tmp_path / "wallets.sqlite")
    bot = WalletIntelligenceFlowSniper(ledger, min_reserve_sol=0.5, stake_sol=0.01)
    bot.on_transaction(tx("mint", "s1", 10, 100))
    assert bot.on_transaction(tx("mint", "s2", 10, 101))["reason"] == "confirmation_not_in_later_slot"


def test_delayed_exact_curve_entry_exit_and_restart(tmp_path):
    from pumpbot.wallet_intelligence_flow_sniper import WalletIntelligencePaperRunner
    db_path = tmp_path / "wallets.sqlite"
    ledger = WalletIntelligence(db_path)
    engine = WalletIntelligenceFlowSniper(ledger, min_reserve_sol=0.5, stake_sol=0.01)
    runner = WalletIntelligencePaperRunner(engine, db_path, execution_delay_s=0.5,
                                           take_profit=0.20, stop_loss=0.12, max_hold_s=30)
    def row(sig, slot, ts, observed, price=1.0, vsol=2_000_000_000,
            vtoken=1_000_000_000, buy=1.2):
        value = tx("mint", sig, slot, ts, buy=buy, price=price, vsol=vsol, vtoken=vtoken)
        value["observed_at_epoch"] = observed
        value["fee_bps"] = 100
        value["creator_fee_bps"] = 50
        return value
    assert runner.process(row("s1", 10, 100, 100.0))["decision"] == "signal"
    assert runner.process(row("s2", 11, 101, 100.1))["decision"] == "confirmed"
    assert runner.process(row("s3", 12, 102, 100.2))["decision"].startswith("paper_entry_candidate")
    assert runner.process(row("s4", 13, 103, 100.4))["decision"] == "waiting_delayed_later_slot_entry"
    entered = runner.process(row("s5", 14, 104, 100.8, vsol=2_200_000_000, vtoken=900_000_000))
    assert entered["decision"] == "paper_entry_filled"
    restored_engine = WalletIntelligenceFlowSniper(WalletIntelligence(db_path),
                                                    min_reserve_sol=0.5, stake_sol=0.01)
    restored = WalletIntelligencePaperRunner(restored_engine, db_path, execution_delay_s=0.5)
    assert restored.position["mint"] == "mint"
    # A profitable executable curve quote creates a delayed exit, never an instant fill.
    mark = row("s6", 15, 105, 101.0, vsol=3_000_000_000, vtoken=800_000_000)
    decision = restored.process(mark)
    assert decision["decision"] == "exit_triggered_waiting_delay"
    early = row("s7", 16, 106, 101.4, vsol=3_000_000_000, vtoken=800_000_000)
    assert restored.process(early)["decision"] == "waiting_delayed_later_slot_exit"
    eligible = row("s8", 17, 107, 101.6, vsol=3_000_000_000, vtoken=800_000_000)
    assert restored.process(eligible)["decision"] == "paper_exit_filled"
    assert restored.position is None

def test_selected_wallet_strategy_dispatches_from_timely_processed_feed(monkeypatch):
    monkeypatch.setenv("SNIPER_SOL_USD", "150")
    from pumpbot.sniper import Launch, Sniper

    class Journal:
        def __init__(self): self.records = []
        def write(self, name, payload): self.records.append((name, payload))

    class Runner:
        def __init__(self): self.calls = []
        def process(self, value, *, observed_at):
            self.calls.append((value, observed_at))
            return {"decision": "signal", "reason": "multi_buyer_positive_flow"}

    import queue
    bot = Sniper.__new__(Sniper)
    bot.j = Journal()
    bot.wallet_intelligence_runner = Runner()
    bot.wallet_intelligence_queue = queue.Queue()
    bot.launches = {
        "mint": Launch(mint="mint", created_at=100, creator="creator",
                       symbol="TEST", name="Test", create_signature="create")
    }
    events = [
        ("trade", {"mint":"mint","timestamp":101,"user":"buyer-a","is_buy":True,
                   "sol_amount":700_000_000,"token_amount":100_000_000,
                   "virtual_sol_reserves":2_000_000_000,"virtual_token_reserves":1_000_000_000,
                   "fee_bps":100,"creator_fee_bps":50}),
        ("trade", {"mint":"mint","timestamp":101,"user":"buyer-b","is_buy":True,
                   "sol_amount":600_000_000,"token_amount":90_000_000,
                   "virtual_sol_reserves":2_600_000_000,"virtual_token_reserves":910_000_000,
                   "fee_bps":100,"creator_fee_bps":50}),
    ]
    count = bot._dispatch_wallet_intelligence_processed(events, "sig", 50, 101.2, 101.25, bot.launches)
    assert count == 1
    assert bot.wallet_intelligence_runner.calls == []
    summary, observed_at = bot.wallet_intelligence_queue.get_nowait()
    assert summary["buyer_count"] == 2
    assert summary["wallet_buy_sol"] == {"buyer-a": 0.7, "buyer-b": 0.6}
    assert summary["source_mode"] == "processed_websocket"
    assert observed_at == 101.25
    assert any(name == "sniper_wallet_intelligence_transactions" for name, _ in bot.j.records)


def test_selected_wallet_strategy_rejects_stale_processed_transactions(monkeypatch):
    monkeypatch.setenv("SNIPER_SOL_USD", "150")
    from pumpbot.sniper import Launch, Sniper

    class Journal:
        def __init__(self): self.records = []
        def write(self, name, payload): self.records.append((name, payload))

    class Runner:
        def __init__(self): self.calls = []
        def process(self, value, *, observed_at): self.calls.append(value); return {"decision": "signal"}

    bot = Sniper.__new__(Sniper)
    bot.j = Journal()
    bot.wallet_intelligence_runner = Runner()
    bot.launches = {
        "mint": Launch(mint="mint", created_at=100, creator="creator",
                       symbol="TEST", name="Test", create_signature="create")
    }
    events = [("trade", {"mint":"mint","timestamp":101,"user":"buyer-a","is_buy":True,
                         "sol_amount":1_000_000_000,"token_amount":100_000_000,
                         "virtual_sol_reserves":2_000_000_000,
                         "virtual_token_reserves":1_000_000_000})]
    count = bot._dispatch_wallet_intelligence_processed(events, "stale", 49, 110.0, 110.0, bot.launches)
    assert count == 0
    assert bot.wallet_intelligence_runner.calls == []
    assert any(name == "sniper_wallet_intelligence_skips" for name, _ in bot.j.records)



def test_processed_dispatch_reports_unregistered_mints_without_fabricating_launches(monkeypatch):
    monkeypatch.setenv("SNIPER_SOL_USD", "150")
    from pumpbot.sniper import Launch, Sniper
    import queue

    class Journal:
        def __init__(self): self.records = []
        def write(self, name, payload): self.records.append((name, payload))

    class Runner:
        def process(self, value, *, observed_at):
            return {"decision": "signal"}

    bot = Sniper.__new__(Sniper)
    bot.j = Journal()
    bot.wallet_intelligence_runner = Runner()
    bot.wallet_intelligence_queue = queue.Queue()
    bot.launches = {
        "known": Launch(mint="known", created_at=100, creator="creator",
                        symbol="KNOWN", name="Known", create_signature="create")
    }
    events = [
        ("trade", {"mint":"known","timestamp":101,"user":"buyer-a","is_buy":True,
                   "sol_amount":700_000_000,"token_amount":100_000_000,
                   "virtual_sol_reserves":2_000_000_000,"virtual_token_reserves":1_000_000_000}),
        ("trade", {"mint":"missing","timestamp":101,"user":"buyer-b","is_buy":True,
                   "sol_amount":600_000_000,"token_amount":90_000_000,
                   "virtual_sol_reserves":2_600_000_000,"virtual_token_reserves":910_000_000}),
    ]
    count = bot._dispatch_wallet_intelligence_processed(
        events, "coverage-sig", 50, 101.2, 101.25, bot.launches
    )
    assert count == 1
    coverage = [row for name, row in bot.j.records
                if name == "sniper_wallet_intelligence_coverage"][-1]
    assert coverage["trade_event_count"] == 2
    assert coverage["unique_trade_mints"] == 2
    assert coverage["registered_trade_mints"] == 1
    assert coverage["missing_launch_registry_mints"] == 1
    assert coverage["missing_mints_sample"] == ["missing"]
    skips = [row for name, row in bot.j.records
             if name == "sniper_wallet_intelligence_skips"]
    assert any(row["mint"] == "missing"
               and row["decision"] == "processed_trade_missing_launch_registry"
               for row in skips)
