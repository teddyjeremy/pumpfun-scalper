import json

import pytest

from pumpbot.sniper_event_overrides import (
    EXPECTED_MINT,
    EXPECTED_SLOT,
    apply_public_rpc_override,
)


def _write_jsonl(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def test_apply_verified_public_rpc_override_replaces_incomplete_slot(tmp_path):
    previous = "previous-signature"
    next_signature = "next-signature"
    old_row = {
        "mint": EXPECTED_MINT, "slot": EXPECTED_SLOT,
        "signature": previous, "block_event_index": 0,
        "block_transaction_index": 139, "quote_mint": "SOL",
    }
    other_row = {"mint": "OtherMint", "slot": EXPECTED_SLOT, "signature": "other"}
    _write_jsonl(tmp_path / "sniper_tape_block_ordered_sniper.jsonl", [old_row, other_row])

    public_rows = [
        {
            "mint": EXPECTED_MINT, "slot": EXPECTED_SLOT,
            "signature": previous, "block_event_index": 0,
            "block_transaction_index": 139, "quote_mint": "SOL",
        },
        {
            "mint": EXPECTED_MINT, "slot": EXPECTED_SLOT,
            "signature": next_signature, "block_event_index": 1,
            "block_transaction_index": 142, "quote_mint": "SOL",
        },
    ]
    audit = {
        "results": [{
            "run": "run17",
            "mint": EXPECTED_MINT,
            "slot": EXPECTED_SLOT,
            "both_boundary_signatures_confirmed": True,
            "observed_previous_signature": previous,
            "observed_next_signature": next_signature,
            "confirmed_target_trade_events": [old_row],
            "independent_public_rpc": {
                "same_transaction_order": True,
                "canonical_path_continuous": True,
                "confirmed_target_trade_events": public_rows,
                "events_only_in_public_rpc": [public_rows[1]],
            },
        }]
    }
    audit_path = tmp_path / "audit.json"
    audit_path.write_text(json.dumps(audit), encoding="utf-8")

    result = apply_public_rpc_override(str(tmp_path), str(audit_path))
    rows = [
        json.loads(line) for line in
        (tmp_path / "sniper_tape_block_ordered_sniper.jsonl").read_text().splitlines()
    ]
    target = [
        row for row in rows
        if row.get("mint") == EXPECTED_MINT and row.get("slot") == EXPECTED_SLOT
    ]
    assert result["helius_event_rows_replaced"] == 1
    assert result["public_rpc_event_rows_written"] == 2
    assert result["additional_events_recovered"] == 1
    assert len(target) == 2
    assert {row["signature"] for row in target} == {previous, next_signature}
    assert all(row["block_order_source"] == "solana_public_rpc_confirmed" for row in target)


def test_override_refuses_non_continuous_public_path(tmp_path):
    _write_jsonl(tmp_path / "sniper_tape_block_ordered_sniper.jsonl", [])
    audit = {
        "results": [{
            "run": "run17",
            "both_boundary_signatures_confirmed": True,
            "independent_public_rpc": {
                "same_transaction_order": True,
                "canonical_path_continuous": False,
                "confirmed_target_trade_events": [],
            },
        }]
    }
    audit_path = tmp_path / "audit.json"
    audit_path.write_text(json.dumps(audit), encoding="utf-8")
    with pytest.raises(ValueError, match="not continuous"):
        apply_public_rpc_override(str(tmp_path), str(audit_path))


def test_override_skips_when_inner_cpi_tape_already_matches_public_rpc(tmp_path):
    previous = "previous-signature"
    next_signature = "next-signature"
    recovered_rows = [
        {
            "mint": EXPECTED_MINT, "slot": EXPECTED_SLOT,
            "signature": previous, "block_event_index": 0,
            "block_transaction_index": 139, "quote_mint": "SOL",
            "side": "sell", "sol_amount_raw": 100,
            "token_amount_raw": 200, "virtual_sol_reserves_raw": 300,
            "virtual_token_reserves_raw": 400,
            "block_order_source": "helius_getBlock_confirmed",
        },
        {
            "mint": EXPECTED_MINT, "slot": EXPECTED_SLOT,
            "signature": next_signature, "block_event_index": 1,
            "block_transaction_index": 142, "quote_mint": "SOL",
            "side": "sell", "sol_amount_raw": 150,
            "token_amount_raw": 250, "virtual_sol_reserves_raw": 450,
            "virtual_token_reserves_raw": 350,
            "block_order_source": "helius_getBlock_confirmed",
        },
    ]
    _write_jsonl(tmp_path / "sniper_tape_block_ordered_sniper.jsonl", recovered_rows)
    audit = {
        "results": [{
            "run": "run17",
            "both_boundary_signatures_confirmed": True,
            "observed_previous_signature": previous,
            "observed_next_signature": next_signature,
            "confirmed_target_trade_events": [recovered_rows[0]],
            "independent_public_rpc": {
                "same_transaction_order": True,
                "canonical_path_continuous": True,
                "confirmed_target_trade_events": [
                    {**row, "block_order_source": "helius_getBlock_confirmed"}
                    for row in recovered_rows
                ],
                "events_only_in_public_rpc": [recovered_rows[1]],
            },
        }]
    }
    audit_path = tmp_path / "audit.json"
    audit_path.write_text(json.dumps(audit), encoding="utf-8")

    before = (tmp_path / "sniper_tape_block_ordered_sniper.jsonl").read_text()
    result = apply_public_rpc_override(str(tmp_path), str(audit_path))
    after = (tmp_path / "sniper_tape_block_ordered_sniper.jsonl").read_text()

    assert result["already_recovered_by_inner_event_cpi"] is True
    assert result["helius_event_rows_preserved"] == 2
    assert before == after
