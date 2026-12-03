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
