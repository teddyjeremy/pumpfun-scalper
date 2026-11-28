"""Apply independently verified confirmed-block Pump event-CPI backfills.

The audit artifact is the source of truth for candidate mints that were rejected
before they became simulator trades, plus the two previously unresolved open
position boundaries. Helius and PublicNode CPI event sequences must agree before
any tape rows are replaced.
"""
from __future__ import annotations

import argparse
import json
import os
from collections import defaultdict

from pumpbot.curve_replay import read_jsonl, validate_observed_transition
from pumpbot.events import spot_quote_per_token

EVENT_KEYS = (
    "signature", "block_transaction_index", "block_event_index", "side",
    "sol_amount_raw", "token_amount_raw",
    "virtual_sol_reserves_raw", "virtual_token_reserves_raw",
)


def _order_value(row: dict, key: str, fallback: int) -> int:
    value = row.get(key)
    return int(value) if value is not None else int(fallback)


def _load_launches(data_dir: str) -> dict[str, dict]:
    return {
        row["mint"]: row
        for row in read_jsonl(os.path.join(data_dir, "sniper_launches_sniper.jsonl"))
        if row.get("mint")
    }


def _transaction_map(slot_case: dict, provider: str) -> dict[str, dict]:
    result = {}
    for suffix in ("target_event_transactions", "unparsed_target_transactions"):
        for tx in slot_case.get(f"{provider}_{suffix}") or []:
            signature = tx.get("signature")
            if signature:
                result[str(signature)] = tx
    return result


def _cpi_events(slot_case: dict, provider: str, mint: str) -> list[dict]:
    events = []
    for tx in _transaction_map(slot_case, provider).values():
        for diagnostic in (tx.get("balance_deltas") or {}).get("event_cpi_diagnostics") or []:
            event = diagnostic.get("decoded_event") or {}
            if (
                not diagnostic.get("is_anchor_event_cpi")
                or diagnostic.get("event_kind") != "trade"
                or event.get("mint") != mint
                or event.get("quote_mint") != "SOL"
            ):
                continue
            events.append({
                "transaction_index": int(tx["transaction_index"]),
                "signature": tx["signature"],
                "outer_instruction_index": int(diagnostic.get("outer_instruction_index", -1)),
                "instruction_index": int(diagnostic.get("instruction_index", -1)),
                "event": event,
            })
    events.sort(key=lambda row: (
        row["transaction_index"], row["outer_instruction_index"],
        row["instruction_index"],
    ))
    return events


def _event_key(row: dict) -> tuple:
    return tuple(row.get(key) for key in EVENT_KEYS)


def _cpi_key(row: dict) -> tuple:
    event = row["event"]
    return (
        row["transaction_index"], row["outer_instruction_index"],
        row["instruction_index"], row["signature"],
        "buy" if event.get("is_buy") else "sell",
        int(event.get("sol_amount") or 0),
        int(event.get("token_amount") or 0),
        int(event.get("virtual_sol_reserves") or 0),
        int(event.get("virtual_token_reserves") or 0),
    )


def _row_from_cpi(item: dict, mint: str, symbol: str, slot: int,
                  event_index: int, launch: dict) -> dict:
    event = item["event"]
    timestamp = int(event.get("timestamp") or 0)
    virtual_sol = int(event.get("virtual_sol_reserves") or 0)
    virtual_token = int(event.get("virtual_token_reserves") or 0)
    return {
        "mint": mint,
        "symbol": symbol or launch.get("symbol") or mint[:8],
        "t_plus": timestamp - int(launch.get("created_at") or timestamp),
        "block_timestamp": timestamp,
        "slot": int(slot),
        "signature": item["signature"],
        "side": "buy" if event.get("is_buy") else "sell",
        "trader": event.get("user"),
        "creator": event.get("creator"),
        "quote_mint": "SOL",
        "price_sol": spot_quote_per_token(virtual_sol, virtual_token) if virtual_sol and virtual_token else None,
        "sol_amount_raw": event.get("sol_amount"),
        "token_amount_raw": event.get("token_amount"),
        "virtual_sol_reserves_raw": virtual_sol,
        "virtual_token_reserves_raw": virtual_token,
        "fee_bps": event.get("fee_bps"),
        "fee_raw": event.get("fee"),
        "creator_fee_bps": event.get("creator_fee_bps"),
        "creator_fee_raw": event.get("creator_fee"),
        "buyback_bps": event.get("buyback_bps"),
        "buyback_fee_raw": event.get("buyback_fee"),
        "cashback_bps": event.get("cashback_bps"),
        "cashback_fee_raw": event.get("cashback"),
        "mayhem_mode": event.get("mayhem_mode", launch.get("is_mayhem_mode", False)),
        "ix_name": event.get("ix_name"),
        "real_sol_reserves_raw": event.get("real_sol_reserves"),
        "real_token_reserves_raw": event.get("real_token_reserves"),
        "block_transaction_index": item["transaction_index"],
        "block_event_index": event_index,
        "block_order_source": "helius_getBlock_confirmed_event_cpi",
        "block_event_source": "pump_anchor_event_cpi",
    }


def _candidate_slot_rows(case: dict, slot_case: dict, launch: dict) -> list[dict]:
    mint = str(case["mint"])
    slot = int(slot_case["slot"])
    provider_rows = {}
    provider_cpi = {}
    for provider in ("helius", "public"):
        cpi = _cpi_events(slot_case, provider, mint)
        provider_cpi[provider] = cpi
        by_signature = defaultdict(list)
        for item in cpi:
            by_signature[item["signature"]].append(item)

        # If a transaction has Pump event-CPI data, use that complete ordered
        # sequence. Otherwise preserve its already-decoded log events.
        rows = []
        log_rows = defaultdict(list)
        for row in slot_case.get(f"{provider}_events") or []:
            if row.get("mint") == mint:
                log_rows[str(row.get("signature") or "")].append(dict(row))
        transaction_map = _transaction_map(slot_case, provider)
        signatures = set(transaction_map) | set(log_rows)
        for signature in signatures:
            if by_signature.get(signature):
                rows.extend(by_signature[signature])
            else:
                rows.extend(log_rows.get(signature, []))
        rows.sort(key=lambda row: (
            int(row["transaction_index"]) if "event" in row
            else int(row.get("block_transaction_index") or 0),
            int(row["outer_instruction_index"]) if "event" in row
            else int(row.get("block_event_index") or 0),
            int(row["instruction_index"]) if "event" in row else 0,
        ))
        provider_rows[provider] = rows

    helius_cpi_keys = [_cpi_key(row) for row in provider_cpi["helius"]]
    public_cpi_keys = [_cpi_key(row) for row in provider_cpi["public"]]
    if helius_cpi_keys != public_cpi_keys:
        raise ValueError(
            f"{case['run']} {mint} slot {slot}: Helius/PublicNode event-CPI sequences differ"
        )

    def normalized(rows: list[dict]) -> list[tuple]:
        result = []
        for row in rows:
            if "event" in row:
                event = row["event"]
                result.append((
                    row["signature"], row["transaction_index"],
                    "buy" if event.get("is_buy") else "sell",
                    int(event.get("sol_amount") or 0),
                    int(event.get("token_amount") or 0),
                    int(event.get("virtual_sol_reserves") or 0),
                    int(event.get("virtual_token_reserves") or 0),
                ))
            else:
                result.append((
                    row.get("signature"), int(row.get("block_transaction_index") or 0),
                    row.get("side"), int(row.get("sol_amount_raw") or 0),
                    int(row.get("token_amount_raw") or 0),
                    int(row.get("virtual_sol_reserves_raw") or 0),
                    int(row.get("virtual_token_reserves_raw") or 0),
                ))
        return result

    if normalized(provider_rows["helius"]) != normalized(provider_rows["public"]):
        raise ValueError(
            f"{case['run']} {mint} slot {slot}: Helius/PublicNode reconstructed event rows differ"
        )

    # Rebuild per-transaction event indices from exact CPI instruction order.
    rows = []
    event_indices = defaultdict(int)
    for item in provider_rows["helius"]:
        if "event" in item:
            index = event_indices[item["signature"]]
            event_indices[item["signature"]] += 1
            rows.append(_row_from_cpi(
                item, mint, str(case.get("symbol") or ""), slot, index, launch
            ))
        else:
            rows.append(dict(item))
    rows.sort(key=lambda row: (
        int(row.get("block_transaction_index") or 0),
        int(row.get("block_event_index") or 0),
    ))
    return rows


def _validate_candidate_case(case: dict, rows: list[dict]) -> None:
    signatures = {row.get("signature") for row in rows}
    for boundary in ("previous_signature", "next_signature"):
        if case.get(boundary) not in signatures:
            raise ValueError(
                f"{case['run']} {case['symbol']}: missing {boundary} in reconstructed events"
            )
    for previous, current in zip(rows, rows[1:]):
        check = validate_observed_transition(previous, current)
        if not check.get("ok"):
            raise ValueError(
                f"{case['run']} {case['symbol']} slot path remains discontinuous: "
                f"{previous.get('signature')} -> {current.get('signature')} "
                f"({check.get('reason')})"
            )


def build_backfills(candidate_audit_path: str, unresolved_audit_path: str,
                    run15_data: str, run17_data: str) -> dict:
    with open(candidate_audit_path, encoding="utf-8") as handle:
        candidate_audit = json.load(handle)
    with open(unresolved_audit_path, encoding="utf-8") as handle:
        unresolved_audit = json.load(handle)

    data_dirs = {"run15": run15_data, "run17": run17_data}
    launches = {run: _load_launches(path) for run, path in data_dirs.items()}
    replacements: dict[str, dict[tuple[str, int], list[dict]]] = {
        "run15": {}, "run17": {},
    }

    for case in candidate_audit.get("results") or []:
        run = str(case.get("run") or "")
        if run not in replacements:
            raise ValueError(f"unexpected candidate audit run: {run}")
        case_rows = []
        for slot_case in case.get("slots") or []:
            slot_rows = _candidate_slot_rows(
                case, slot_case, launches[run].get(case["mint"], {})
            )
            case_rows.extend(slot_rows)
            key = (str(case["mint"]), int(slot_case["slot"]))
            if key in replacements[run] and [
                _event_key(row) for row in replacements[run][key]
            ] != [_event_key(row) for row in slot_rows]:
                raise ValueError(f"conflicting duplicate candidate backfill: {run} {key}")
            replacements[run][key] = slot_rows
        _validate_candidate_case(case, sorted(
            case_rows,
            key=lambda row: (
                int(row.get("slot") or 0),
                int(row.get("block_transaction_index") or 0),
                int(row.get("block_event_index") or 0),
            ),
        ))

    unresolved_results = unresolved_audit.get("results") or []
    for result in unresolved_results:
        run = str(result.get("run") or "")
        if run not in replacements:
            raise ValueError(f"unexpected unresolved audit run: {run}")
        public = result.get("independent_public_rpc") or {}
        if not (
            result.get("both_boundary_signatures_confirmed")
            and result.get("canonical_path_continuous")
            and public.get("same_transaction_order")
            and public.get("same_target_events")
            and public.get("canonical_path_continuous")
            and not public.get("events_only_in_helius")
            and not public.get("events_only_in_public_rpc")
        ):
            raise ValueError(
                f"{run} {result.get('symbol')}: unresolved boundary audit is not independently verified"
            )
        helius_rows = result.get("confirmed_target_trade_events") or []
        public_rows = public.get("confirmed_target_trade_events") or []
        if [_event_key(row) for row in helius_rows] != [_event_key(row) for row in public_rows]:
            raise ValueError(f"{run} {result.get('symbol')}: Helius/PublicNode event rows differ")
        for row in helius_rows:
            clean = dict(row)
            clean["block_order_source"] = "helius_getBlock_confirmed_event_cpi"
            clean["block_event_source"] = "pump_anchor_event_cpi"
            key = (str(clean["mint"]), int(clean["slot"]))
            replacements[run][key] = [
                existing for existing in replacements[run].get(key, [])
                if existing.get("signature") != clean.get("signature")
            ] + [clean]
        # Validate the full confirmed event path, not just the previously failing edge.
        for previous, current in zip(helius_rows, helius_rows[1:]):
            check = validate_observed_transition(previous, current)
            if not check.get("ok"):
                raise ValueError(f"{run} {result.get('symbol')}: confirmed event path is discontinuous")

    return {
        "model": "independently verified confirmed-block Pump event-CPI tape backfill",
        "read_only_sources": True,
        "candidate_gap_cases": len(candidate_audit.get("results") or []),
        "unresolved_open_position_cases": len(unresolved_results),
        "replacements": replacements,
    }


def apply_backfills(report: dict) -> dict:
    summary = {
        "model": report["model"],
        "candidate_gap_cases": report["candidate_gap_cases"],
        "unresolved_open_position_cases": report["unresolved_open_position_cases"],
        "runs": {},
    }
    for run, targets in report["replacements"].items():
        data_dir = report["data_dirs"][run]
        tape_path = os.path.join(data_dir, "sniper_tape_block_ordered_sniper.jsonl")
        tape = read_jsonl(tape_path)
        target_keys = set(targets)
        original_counts = {
            key: sum(
                1 for row in tape
                if row.get("mint") == key[0] and int(row.get("slot") or 0) == key[1]
            )
            for key in target_keys
        }
        kept = [
            (index, row) for index, row in enumerate(tape)
            if (str(row.get("mint") or ""), int(row.get("slot") or 0)) not in target_keys
        ]
        inserted = []
        for key, rows in targets.items():
            inserted.extend((len(tape) + index, dict(row)) for index, row in enumerate(rows))
        merged = kept + inserted
        merged.sort(key=lambda pair: (
            str(pair[1].get("mint") or ""),
            int(pair[1].get("slot") or 0),
            _order_value(pair[1], "block_transaction_index", pair[0]),
            _order_value(pair[1], "block_event_index", pair[0]),
        ))
        with open(tape_path, "w", encoding="utf-8") as handle:
            for _index, row in merged:
                handle.write(json.dumps(row, separators=(",", ":")) + "\n")
        summary["runs"][run] = {
            "target_mint_slots_replaced": len(targets),
            "original_rows_replaced": sum(original_counts.values()),
            "confirmed_rows_written": sum(len(rows) for rows in targets.values()),
            "target_slots": [
                {"mint": mint, "slot": slot,
                 "original_rows": original_counts[(mint, slot)],
                 "confirmed_rows": len(rows)}
                for (mint, slot), rows in sorted(targets.items())
            ],
        }
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run15-data", required=True)
    parser.add_argument("--run17-data", required=True)
    parser.add_argument("--candidate-audit", required=True)
    parser.add_argument("--unresolved-audit", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    report = build_backfills(
        args.candidate_audit, args.unresolved_audit,
        args.run15_data, args.run17_data,
    )
    report["data_dirs"] = {"run15": args.run15_data, "run17": args.run17_data}
    summary = apply_backfills(report)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
