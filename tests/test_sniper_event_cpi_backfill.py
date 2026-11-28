from pumpbot.sniper_event_cpi_backfill import (
    _candidate_slot_rows,
    _validate_candidate_case,
)


def _event(vsol, vtoken, sol, token):
    return {
        "mint": "CandidateMint",
        "quote_mint": "SOL",
        "is_buy": True,
        "sol_amount": sol,
        "token_amount": token,
        "virtual_sol_reserves": vsol,
        "virtual_token_reserves": vtoken,
        "timestamp": 100,
        "user": "buyer",
        "creator": "creator",
        "fee_bps": 95,
        "fee": 1,
        "creator_fee_bps": 30,
        "creator_fee": 1,
        "buyback_bps": 5000,
        "buyback_fee": 1,
        "cashback_bps": 0,
        "cashback": 0,
        "mayhem_mode": False,
        "ix_name": "buy",
        "real_sol_reserves": vsol,
        "real_token_reserves": vtoken,
    }


def _tx(index, signature, event):
    return {
        "transaction_index": index,
        "signature": signature,
        "balance_deltas": {
            "event_cpi_diagnostics": [{
                "is_anchor_event_cpi": True,
                "event_kind": "trade",
                "outer_instruction_index": 0,
                "instruction_index": 2,
                "decoded_event": event,
            }],
        },
    }


def test_candidate_backfill_uses_full_identical_cpi_sequence_not_truncated_logs():
    first = _event(30_010, 999_900, 10, 100)
    second = _event(30_020, 999_800, 10, 100)
    case = {
        "run": "run15",
        "symbol": "TEST",
        "mint": "CandidateMint",
        "previous_signature": "first",
        "next_signature": "second",
    }
    slot_case = {
        "slot": 123,
        "helius_target_event_transactions": [
            _tx(10, "first", first), _tx(11, "second", second),
        ],
        "public_target_event_transactions": [
            _tx(10, "first", first), _tx(11, "second", second),
        ],
        # Logs only expose one event per transaction. The CPI data contains
        # the complete transaction event sequence.
        "helius_events": [],
        "public_events": [],
    }

    rows = _candidate_slot_rows(case, slot_case, {"created_at": 90})

    assert [row["signature"] for row in rows] == ["first", "second"]
    assert [row["block_event_index"] for row in rows] == [0, 0]
    assert all(row["block_event_source"] == "pump_anchor_event_cpi" for row in rows)
    _validate_candidate_case(case, rows)


def test_candidate_backfill_rejects_rpc_event_cpi_disagreement():
    first = _event(30_010, 999_900, 10, 100)
    second = _event(30_020, 999_800, 10, 100)
    different = _event(30_021, 999_800, 11, 100)
    case = {"run": "run15", "symbol": "TEST", "mint": "CandidateMint"}
    slot_case = {
        "slot": 123,
        "helius_target_event_transactions": [_tx(10, "first", first)],
        "public_target_event_transactions": [_tx(10, "first", different)],
        "helius_events": [],
        "public_events": [],
    }

    try:
        _candidate_slot_rows(case, slot_case, {})
    except ValueError as exc:
        assert "sequences differ" in str(exc)
    else:
        raise AssertionError("expected mismatched RPC CPI event sequences to be rejected")
