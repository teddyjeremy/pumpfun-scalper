from pumpbot import slot_order


def test_confirmed_block_decodes_cpi_events_when_logs_are_absent(monkeypatch):
    mint = "MintFromCpi"
    decoded = {
        "mint": mint,
        "quote_mint": "SOL",
        "timestamp": 1_795_000_000,
        "virtual_sol_reserves": 40_000_000_000,
        "virtual_token_reserves": 800_000_000_000_000,
        "is_buy": True,
        "user": "Trader",
    }
    called = []

    def decode(transaction):
        called.append(transaction)
        return [("trade", decoded)]

    monkeypatch.setattr(slot_order, "events_from_transaction", decode)
    transaction = {
        "transaction": {"signatures": ["signature-cpi-only"]},
        "meta": {
            "logMessages": None,
            "innerInstructions": [{"index": 0, "instructions": [{"data": "cpi"}]}],
        },
    }

    rows, summary = slot_order.rows_from_block(
        {"transactions": [transaction]}, 123, {mint}, {}
    )

    assert called == [transaction]
    assert len(rows) == 1
    assert rows[0]["signature"] == "signature-cpi-only"
    assert rows[0]["slot"] == 123
    assert rows[0]["block_transaction_index"] == 0
    assert summary["transactions_without_logs"] == 1
    assert summary["decoded_target_trade_events"] == 1
