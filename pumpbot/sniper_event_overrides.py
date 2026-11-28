"""Apply verified confirmed-block event overrides to a temporary research tape.

The override is intentionally narrow: it only replaces the LEANSOL events in Run 17
slot 474986380 when Helius and the independent public RPC agree on transaction order,
and the public RPC's complete target-mint event path is continuous.
"""
from __future__ import annotations

import json
import os
from collections import Counter

from pumpbot.curve_replay import read_jsonl

EXPECTED_RUN = "run17"
EXPECTED_MINT = "83pohRaaQtTFzY9p1D6rYhmJnr5knE5MkLvZU1EUpump"
EXPECTED_SLOT = 474986380


def apply_public_rpc_override(data_dir: str, audit_json_path: str) -> dict:
    with open(audit_json_path, encoding="utf-8") as handle:
        audit = json.load(handle)

    result = next(
        (row for row in audit.get("results", []) if row.get("run") == EXPECTED_RUN),
        None,
    )
    if result is None:
        raise ValueError(f"{EXPECTED_RUN} missing from confirmed-block audit")
    public = result.get("independent_public_rpc") or {}
    if not public.get("same_transaction_order"):
        raise ValueError("public RPC and Helius block transaction order do not match")
    if not public.get("canonical_path_continuous"):
        raise ValueError("public RPC target-mint path is not continuous")
    if not result.get("both_boundary_signatures_confirmed"):
        raise ValueError("Helius block is missing one of the observed boundary signatures")
    if not public.get("confirmed_target_trade_events"):
        raise ValueError("public RPC returned no canonical target-mint events")

    events = list(public["confirmed_target_trade_events"])
    if any(row.get("mint") != EXPECTED_MINT for row in events):
        raise ValueError("public RPC override contains an unexpected mint")
    if any(int(row.get("slot") or 0) != EXPECTED_SLOT for row in events):
        raise ValueError("public RPC override contains an unexpected slot")
    if any(row.get("quote_mint") != "SOL" for row in events):
        raise ValueError("public RPC override contains a non-SOL quote event")

    signatures = {row.get("signature") for row in events}
    if result["observed_previous_signature"] not in signatures:
        raise ValueError("public RPC override is missing the previous boundary signature")
    if result["observed_next_signature"] not in signatures:
        raise ValueError("public RPC override is missing the next boundary signature")

    helius_events = result.get("confirmed_target_trade_events") or []
    public_only = public.get("events_only_in_public_rpc") or []
    if len(events) <= len(helius_events) or not public_only:
        raise ValueError("public RPC does not provide additional events over Helius")

    tape_path = os.path.join(data_dir, "sniper_tape_block_ordered_sniper.jsonl")
    tape = read_jsonl(tape_path)
    original = [
        row for row in tape
        if row.get("mint") == EXPECTED_MINT and int(row.get("slot") or 0) == EXPECTED_SLOT
    ]
    def event_key(row):
        return tuple(row.get(key) for key in (
            "signature", "block_transaction_index", "block_event_index",
            "side", "sol_amount_raw", "token_amount_raw",
            "virtual_sol_reserves_raw", "virtual_token_reserves_raw",
        ))

    # Inner event-CPI decoding may already have recovered the same full event
    # sequence from Helius. In that case preserve the Helius-derived rows and
    # do not overwrite them with the older explicit public-RPC override.
    if len(original) == len(events) and [
        event_key(row) for row in original
    ] == [
        event_key(row) for row in events
    ]:
        return {
            "run": EXPECTED_RUN,
            "mint": EXPECTED_MINT,
            "slot": EXPECTED_SLOT,
            "source": "Helius confirmed block inner event-CPI payloads",
            "already_recovered_by_inner_event_cpi": True,
            "transaction_order_matches_public_rpc": True,
            "public_rpc_path_continuous": True,
            "helius_event_rows_preserved": len(original),
            "public_rpc_event_rows_verified": len(events),
            "no_interpolation_or_synthetic_events": True,
        }

    if len(original) != len(helius_events):
        raise ValueError(
            "Run 17 tape row count matches neither the Helius log audit nor "
            "the independently confirmed public-RPC event sequence: "
            f"tape={len(original)}, Helius-log={len(helius_events)}, "
            f"public-RPC={len(events)}"
        )

    unique_keys = [
        (row.get("signature"), int(row.get("block_event_index") or 0))
        for row in events
    ]
    if len(unique_keys) != len(set(unique_keys)):
        raise ValueError("public RPC override contains duplicate event keys")

    first_index = next(
        i for i, row in enumerate(tape)
        if row.get("mint") == EXPECTED_MINT and int(row.get("slot") or 0) == EXPECTED_SLOT
    )
    insert_index = sum(
        1 for row in tape[:first_index]
        if not (
            row.get("mint") == EXPECTED_MINT
            and int(row.get("slot") or 0) == EXPECTED_SLOT
        )
    )
    kept = [
        row for row in tape
        if not (
            row.get("mint") == EXPECTED_MINT
            and int(row.get("slot") or 0) == EXPECTED_SLOT
        )
    ]
    replacement = []
    for row in events:
        clean = dict(row)
        clean["block_order_source"] = "solana_public_rpc_confirmed"
        replacement.append(clean)
    replacement.sort(key=lambda row: (
        int(row.get("block_transaction_index") or 0),
        int(row.get("block_event_index") or 0),
    ))
    kept[insert_index:insert_index] = replacement

    with open(tape_path, "w", encoding="utf-8") as handle:
        for row in kept:
            handle.write(json.dumps(row, separators=(",", ":")) + "\n")

    signature_counts = Counter(row["signature"] for row in replacement)
    return {
        "run": EXPECTED_RUN,
        "mint": EXPECTED_MINT,
        "slot": EXPECTED_SLOT,
        "source": "Solana public mainnet RPC confirmed block",
        "transaction_order_matches_helius": True,
        "public_rpc_path_continuous": True,
        "helius_event_rows_replaced": len(original),
        "public_rpc_event_rows_written": len(replacement),
        "additional_events_recovered": len(replacement) - len(original),
        "events_only_in_public_rpc": len(public_only),
        "transactions_with_recovered_events": {
            signature: count for signature, count in sorted(signature_counts.items())
        },
        "boundary_signatures": {
            "previous": result["observed_previous_signature"],
            "next": result["observed_next_signature"],
        },
        "no_interpolation_or_synthetic_events": True,
    }


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--audit-json", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    result = apply_public_rpc_override(args.data_dir, args.audit_json)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2)


if __name__ == "__main__":
    main()
