#!/usr/bin/env python3
"""Fail a paper-observation workflow when confirmed-slot capture is incomplete."""
from __future__ import annotations

import argparse
import json
import os


def read_jsonl(path: str) -> list[dict]:
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                rows.append(value)
    return rows


def quality_errors(recovery: dict, dispatch_rows: list[dict] | None = None) -> list[str]:
    dispatch_rows = dispatch_rows or []
    errors = []
    if recovery.get("drain_timed_out") is not False:
        errors.append("confirmed-slot recovery drain did not complete cleanly")
    unresolved = recovery.get("unresolved_slots_at_shutdown") or []
    if unresolved:
        errors.append(f"{len(unresolved)} confirmed slots remain unresolved")
    if recovery.get("overflow_backlog"):
        errors.append(f"{len(recovery['overflow_backlog'])} slots remain in the deferred backlog")
    if recovery.get("failed_reconciliation_ranges"):
        errors.append("one or more confirmed-slot gap-reconciliation ranges failed")
    nonblocking_gaps = recovery.get("nonblocking_gap_ranges") or []
    if nonblocking_gaps:
        errors.append(
            f"{len(nonblocking_gaps)} large websocket reconnect gaps were left nonblocking; historical capture is incomplete"
        )
    if recovery.get("automatic_reconciliation_pending"):
        errors.append("automatic confirmed-slot gap reconciliation is still pending")
    if recovery.get("pending_slots"):
        errors.append(f"{len(recovery['pending_slots'])} slots remain pending")
    if recovery.get("prefetch_tasks_at_shutdown", 0):
        errors.append("confirmed-block prefetch tasks remain unfinished at shutdown")
    if recovery.get("terminal_fetch_failures", 0):
        errors.append(f"{recovery['terminal_fetch_failures']} confirmed block fetches failed permanently")
    if recovery.get("dispatch_failures", 0):
        errors.append(f"{recovery['dispatch_failures']} canonical event dispatches failed")
    highest = recovery.get("highest_notified_slot")
    recovered = recovery.get("last_recovered_slot")
    if highest is not None and (recovered is None or recovered < highest):
        errors.append(
            f"recovery watermark {recovered} did not reach highest notified slot {highest}"
        )
    stale_applied = [
        row for row in dispatch_rows
        if row.get("execution_status") == "applied"
        and isinstance(row.get("feed_age_seconds"), (int, float))
        and row["feed_age_seconds"] > 3.0
    ]
    if stale_applied:
        errors.append(f"{len(stale_applied)} stale confirmed transactions were dispatched to strategies")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="./data")
    args = parser.parse_args()
    recovery_rows = read_jsonl(os.path.join(args.data_dir, "sniper_forward_recovery_shutdown_sniper.jsonl"))
    if not recovery_rows:
        raise SystemExit("No confirmed-slot recovery shutdown report exists")
    dispatch_rows = read_jsonl(os.path.join(args.data_dir, "sniper_four_lane_dispatch_sniper.jsonl"))
    errors = quality_errors(recovery_rows[-1], dispatch_rows)
    if errors:
        for error in errors:
            print(f"::error::{error}")
        raise SystemExit("Paper observation failed its data-integrity gate; artifact is retained for diagnosis")
    print("Paper observation passed: confirmed slots drained, recovery reached the notification watermark, and no stale transactions were strategy-dispatched.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
