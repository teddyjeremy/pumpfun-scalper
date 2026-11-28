#!/usr/bin/env python3
"""Fetch canonical block order for reserve-discontinuous sniper replay windows."""
from __future__ import annotations

import argparse
import json
import os

from pumpbot.slot_order import reconstruct_slot_order


def _load_extra_targets(
    run_name: str,
    candidate_audit_json_paths: list[str] | None = None,
    open_position_audit_json_path: str | None = None,
    simulation_json_path: str | None = None,
    data_dir: str | None = None,
) -> dict[int, set[str]]:
    """Merge candidate-gap, audited-open-position, and full open-position window targets."""
    targets: dict[int, set[str]] = {}

    for candidate_path in candidate_audit_json_paths or []:
        with open(candidate_path, encoding="utf-8") as handle:
            audit = json.load(handle)
        for case in audit.get("results", []):
            if case.get("run") != run_name or case.get("derivation_error"):
                continue
            mint = str(case.get("mint") or "")
            if not mint:
                continue
            slots = {
                int(item["slot"]) for item in case.get("slots", [])
                if item.get("slot") is not None
            }
            if not slots and case.get("previous_slot") is not None and case.get("next_slot") is not None:
                first_slot = min(int(case["previous_slot"]), int(case["next_slot"]))
                last_slot = max(int(case["previous_slot"]), int(case["next_slot"]))
                slots.update(range(first_slot, last_slot + 1))
            for slot in slots:
                targets.setdefault(slot, set()).add(mint)

    if open_position_audit_json_path:
        with open(open_position_audit_json_path, encoding="utf-8") as handle:
            audit = json.load(handle)
        for case in audit.get("results", []):
            if case.get("run") != run_name:
                continue
            mint = str(case.get("mint") or "")
            slot = case.get("slot")
            if mint and slot is not None:
                targets.setdefault(int(slot), set()).add(mint)

    if simulation_json_path:
        if not data_dir:
            raise ValueError("data_dir is required when simulation_json_path is provided")
        from pumpbot.curve_replay import read_jsonl

        with open(simulation_json_path, encoding="utf-8") as handle:
            simulation = json.load(handle)
        session = simulation.get("results", {}).get(run_name, {})
        summary = session.get("summary", {})
        position = summary.get("open_position_at_capture_end") or {}
        mint = str(position.get("mint") or "")
        entry_sequence = position.get("entry_fill_sequence")
        if mint and entry_sequence is not None:
            transactions_path = os.path.join(data_dir, "sniper_transactions_sniper.jsonl")
            for transaction in read_jsonl(transactions_path):
                if transaction.get("mint") != mint:
                    continue
                sequence = transaction.get("observation_sequence")
                slot = transaction.get("slot")
                if sequence is None or slot is None or int(sequence) < int(entry_sequence):
                    continue
                targets.setdefault(int(slot), set()).add(mint)

    return targets

def load_candidate_gap_targets(audit_json_path: str, run_name: str) -> dict[int, set[str]]:
    return _load_extra_targets(run_name, candidate_audit_json_paths=[audit_json_path])


def load_open_position_targets(audit_json_path: str, run_name: str) -> dict[int, set[str]]:
    return _load_extra_targets(run_name, open_position_audit_json_path=audit_json_path)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="./data")
    parser.add_argument("--out", default="./report")
    parser.add_argument("--delay", type=float, default=0.15,
                        help="Seconds between confirmed-block RPC requests")
    parser.add_argument("--run-name", choices=("run15", "run16", "run17"))
    parser.add_argument("--candidate-gap-audit-json", action="append", default=[])
    parser.add_argument("--open-position-audit-json")
    parser.add_argument("--simulation-json")
    args = parser.parse_args()
    api_key = os.environ.get("HELIUS_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("HELIUS_API_KEY is required for canonical slot-order reconstruction")
    extra_targets_by_slot = {}
    if args.candidate_gap_audit_json or args.open_position_audit_json or args.simulation_json:
        if not args.run_name:
            parser.error("--run-name is required with audit JSON inputs")
        extra_targets_by_slot = _load_extra_targets(
            args.run_name, args.candidate_gap_audit_json, args.open_position_audit_json,
            args.simulation_json, args.data_dir,
        )
    report = reconstruct_slot_order(
        args.data_dir, args.out, api_key, delay_seconds=max(0.0, args.delay),
        extra_targets_by_slot=extra_targets_by_slot,
    )
    print(
        "slot-order reconstruction: "
        f"candidate_slots={len(report['candidate_slots'])} "
        f"fetched={len(report['fetched_slots'])} "
        f"failed={len(report['failed_slots'])} "
        f"audit_extra_slots={len(report['audit_extra_slots'])} "
        f"audit_extra_target_pairs={report['audit_extra_target_pairs']} "
        f"event_rows_recovered={report['target_event_rows_recovered']} "
        f"recovered_signatures={report['target_signatures_recovered']}"
    )


if __name__ == "__main__":
    main()
