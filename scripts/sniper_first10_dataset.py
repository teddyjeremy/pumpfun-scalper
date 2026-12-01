#!/usr/bin/env python3
"""Export a reusable first-10-second-per-launch dataset plus outcome tape.

The first 10 seconds are the strategy-information window. The separate outcome
tape preserves later observations needed to simulate exits and holding periods.
This exporter never labels a window complete without independent coverage proof.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections import defaultdict


def read_jsonl(path: str) -> list[dict]:
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            try:
                value = json.loads(line)
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(value, dict):
                rows.append(value)
    return rows


def write_jsonl(path: str, rows: list[dict]) -> str:
    digest = hashlib.sha256()
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            line = json.dumps(row, sort_keys=True, separators=(",", ":"), default=str) + "\n"
            handle.write(line)
            digest.update(line.encode("utf-8"))
    return digest.hexdigest()


def build_dataset(data_dir: str, out_dir: str, *, decision_seconds: float = 10.0,
                  outcome_seconds: float = 60.0) -> dict:
    if decision_seconds <= 0 or outcome_seconds < decision_seconds:
        raise ValueError("outcome window must be >= positive decision window")
    launches = read_jsonl(os.path.join(data_dir, "sniper_launches_sniper.jsonl"))
    tape = read_jsonl(os.path.join(data_dir, "sniper_tape_sniper.jsonl"))
    canonical = read_jsonl(os.path.join(data_dir, "sniper_canonical_events_sniper.jsonl"))
    tape_by_mint, events_by_mint = defaultdict(list), defaultdict(list)
    for row in tape:
        mint = row.get("mint")
        try:
            age = float(row.get("t_plus"))
        except (TypeError, ValueError):
            continue
        if mint and 0 <= age <= outcome_seconds:
            tape_by_mint[str(mint)].append(row)
    for row in canonical:
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        mint = row.get("mint") or payload.get("mint")
        if not mint:
            continue
        events_by_mint[str(mint)].append(row)

    first10_rows, outcome_rows, launch_rows = [], [], []
    coverage = []
    for launch in launches:
        mint = str(launch.get("mint") or "")
        if not mint:
            continue
        created = launch.get("created_at")
        try:
            created = float(created)
        except (TypeError, ValueError):
            created = None
        tape_rows = sorted(tape_by_mint.get(mint, []), key=lambda r: (
            float(r.get("t_plus") or 0), int(r.get("slot") or 0),
            str(r.get("signature") or "")))
        event_rows = []
        for event in events_by_mint.get(mint, []):
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            timestamp = payload.get("timestamp")
            try:
                age = float(timestamp) - created if created is not None and timestamp is not None else None
            except (TypeError, ValueError):
                age = None
            if age is not None and 0 <= age <= decision_seconds:
                event_rows.append({**event, "t_plus_seconds": age})
        early_tape = [r for r in tape_rows if float(r.get("t_plus") or 0) <= decision_seconds]
        later_tape = [r for r in tape_rows if float(r.get("t_plus") or 0) <= outcome_seconds]
        first10_rows.extend({"mint": mint, **r} for r in event_rows)
        outcome_rows.extend({"mint": mint, **r} for r in later_tape)
        observed_ages = [float(r.get("t_plus_seconds")) for r in event_rows]
        observed_ages.extend(float(r.get("t_plus") or 0) for r in early_tape)
        max_age = max(observed_ages, default=None)
        launch_rows.append({
            "mint": mint, "symbol": launch.get("symbol"), "creator": launch.get("creator"),
            "created_at": created, "launch_slot": launch.get("slot"),
            "create_signature": launch.get("create_signature"),
            "decision_window_seconds": decision_seconds,
            "first10_canonical_event_count": len(event_rows),
            "first10_trade_event_count": len(early_tape),
            "first10_unique_buyers": len({r.get("trader") for r in early_tape if r.get("side") == "buy" and r.get("trader")}),
            "first10_unique_sellers": len({r.get("trader") for r in early_tape if r.get("side") == "sell" and r.get("trader")}),
            "observed_first10_max_t_plus": max_age,
            "first10_window_coverage_proven": False,
            "first10_canonical_events": event_rows,
            "first10_trade_tape": early_tape,
        })
        coverage.append({
            "mint": mint, "first10_max_observed_t_plus": max_age,
            "canonical_events": len(event_rows), "trade_events": len(early_tape),
            "coverage_status": "not_proven_by_trade_tape_alone",
        })

    os.makedirs(out_dir, exist_ok=True)
    files = {
        "first10_events.jsonl": write_jsonl(os.path.join(out_dir, "first10_events.jsonl"), first10_rows),
        "outcome_tape.jsonl": write_jsonl(os.path.join(out_dir, "outcome_tape.jsonl"), outcome_rows),
        "launches.jsonl": write_jsonl(os.path.join(out_dir, "launches.jsonl"), launch_rows),
    }
    manifest = {
        "schema_version": 1, "paper_only": True,
        "decision_window_seconds": decision_seconds,
        "outcome_window_seconds": outcome_seconds,
        "launch_count": len(launch_rows),
        "first10_canonical_event_count": len(first10_rows),
        "outcome_tape_trade_count": len(outcome_rows),
        "launches_with_first10_events": sum(x["first10_canonical_event_count"] > 0 for x in launch_rows),
        "launches_with_no_first10_events": sum(x["first10_canonical_event_count"] == 0 for x in launch_rows),
        "coverage_is_independently_proven": False,
        "files_sha256": files,
        "coverage": coverage,
        "limitations": [
            "No-trade windows are retained; absence of trades is not proof of a complete feed window.",
            "The first 10 seconds are the only information available to entry strategies in this dataset.",
            "The outcome tape is retained separately and must never be exposed to entry-signal code.",
            "Canonical events preserve the captured payload and receive/processing metadata; missing events cannot be reconstructed from this export.",
            "A replay must reject ambiguous same-slot transaction ordering unless canonical order is established by the confirmed-block reconstruction artifact.",
        ],
    }
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="./data")
    parser.add_argument("--out", default="./dataset")
    parser.add_argument("--decision-seconds", type=float, default=10.0)
    parser.add_argument("--outcome-seconds", type=float, default=60.0)
    args = parser.parse_args()
    result = build_dataset(args.data_dir, args.out,
                           decision_seconds=args.decision_seconds,
                           outcome_seconds=args.outcome_seconds)
    print(json.dumps({k: v for k, v in result.items() if k != "coverage"}, indent=2))


if __name__ == "__main__":
    main()
