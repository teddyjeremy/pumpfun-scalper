#!/usr/bin/env python3
"""Gate paper decisions on the processed feed; report canonical recovery gaps separately."""
from __future__ import annotations

import argparse
import glob
import json
import os
from typing import Any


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


def quality_warnings(recovery: dict, feed_telemetry: list[dict] | None = None) -> list[str]:
    warnings = []
    feed_telemetry = feed_telemetry or []
    disconnects = sum(row.get("status") == "disconnected" for row in feed_telemetry)
    conflicts = sum(row.get("status") == "conflicting_duplicate_signature" for row in feed_telemetry)
    upgrades = sum(row.get("status") == "signature_payload_upgraded" for row in feed_telemetry)
    if disconnects > 10:
        warnings.append(f"{disconnects} websocket disconnects occurred across configured feed endpoints")
    if conflicts:
        warnings.append(f"{conflicts} conflicting decoded payloads were quarantined across feed endpoints")
    if upgrades:
        warnings.append(f"{upgrades} empty notifications were upgraded when a provider supplied decoded events")
    if recovery.get("drain_timed_out") is not False:
        warnings.append("canonical confirmed-slot recovery did not drain completely")
    unresolved = recovery.get("unresolved_slots_at_shutdown") or []
    if unresolved:
        warnings.append(f"{len(unresolved)} canonical slots remain unresolved")
    if recovery.get("overflow_backlog"):
        warnings.append(f"{len(recovery['overflow_backlog'])} slots remain in the canonical deferred backlog")
    if recovery.get("failed_reconciliation_ranges"):
        warnings.append("one or more canonical gap-reconciliation ranges failed")
    nonblocking_gaps = recovery.get("nonblocking_gap_ranges") or []
    if nonblocking_gaps:
        warnings.append(f"{len(nonblocking_gaps)} large websocket reconnect gaps were left nonblocking")
    if recovery.get("automatic_reconciliation_pending"):
        warnings.append("canonical gap reconciliation is still pending")
    if recovery.get("pending_slots"):
        warnings.append(f"{len(recovery['pending_slots'])} canonical slots remain pending")
    if recovery.get("prefetch_tasks_at_shutdown", 0):
        warnings.append("canonical confirmed-block prefetch tasks remain unfinished")
    if recovery.get("terminal_fetch_failures", 0):
        warnings.append(f"{recovery['terminal_fetch_failures']} canonical block fetches failed permanently")
    if recovery.get("dispatch_failures", 0):
        warnings.append(f"{recovery['dispatch_failures']} canonical event dispatches failed")
    highest = recovery.get("highest_notified_slot")
    recovered = recovery.get("last_recovered_slot")
    if highest is not None and (recovered is None or recovered < highest):
        warnings.append(
            f"canonical recovery watermark {recovered} did not reach highest notified slot {highest}"
        )
    return warnings


def quality_errors(
    recovery: dict,
    dispatch_rows: list[dict] | None = None,
    observer_shutdown: dict | None = None,
    processed_event_rows: list[dict] | None = None,
) -> list[str]:
    dispatch_rows = dispatch_rows or []
    observer_shutdown = observer_shutdown or {}
    processed_event_rows = processed_event_rows or []
    errors = []
    if not observer_shutdown:
        errors.append("no four-lane observer shutdown report exists")
    processed_rows = [
        row for row in dispatch_rows
        if row.get("source_mode") == "processed_websocket"
    ]
    if not processed_rows:
        errors.append("no processed-websocket four-lane dispatch records were captured")
    if not processed_event_rows:
        errors.append("exact processed-event journal is missing or empty")
    event_signatures = {
        str(row.get("signature")) for row in processed_event_rows if row.get("signature")
    }
    applied_signatures = {
        str(row.get("signature")) for row in processed_rows
        if row.get("execution_status") == "applied" and row.get("signature")
    }
    missing_event_rows = applied_signatures - event_signatures
    if missing_event_rows:
        errors.append(
            f"{len(missing_event_rows)} applied processed-feed dispatches lack exact event journal rows"
        )
    event_by_signature = {
        str(row.get("signature")): row for row in processed_event_rows if row.get("signature")
    }
    clock_mismatches = [
        signature for signature in applied_signatures & event_signatures
        if int(event_by_signature[signature].get("decision_received_ms") or 0)
        != int(next((row.get("dispatch_received_ms") or 0 for row in processed_rows
                     if str(row.get("signature")) == signature), 0))
    ]
    if clock_mismatches:
        errors.append(
            f"{len(clock_mismatches)} applied dispatches disagree with exact processed-event decision timestamps"
        )
    if observer_shutdown and observer_shutdown.get("applied_transactions") is not None:
        if int(observer_shutdown["applied_transactions"]) != len(applied_signatures):
            errors.append("observer applied-transaction count does not match dispatch journal")

    invalid_statuses = [
        row for row in processed_rows
        if row.get("execution_status") not in {"applied", "duplicate"}
    ]
    if invalid_statuses:
        errors.append(f"{len(invalid_statuses)} processed-feed transactions failed observer application")

    stale_applied = []
    for row in processed_rows:
        source_age = row.get("feed_age_seconds")
        processing_age = row.get("processing_feed_age_seconds")
        if isinstance(source_age, (int, float)) and not -2.0 <= source_age <= 3.0:
            stale_applied.append(row)
            continue
        if isinstance(processing_age, (int, float)) and not -2.0 <= processing_age <= 3.0:
            stale_applied.append(row)
    if stale_applied:
        errors.append(f"{len(stale_applied)} processed-feed transactions exceeded the freshness limit")

    if observer_shutdown.get("processed_feed_errors", 0):
        errors.append(
            f"{observer_shutdown['processed_feed_errors']} processed-feed observer callback errors occurred"
        )
    if observer_shutdown.get("observer_poisoned") is True:
        errors.append("the processed-feed paper observer was poisoned and quarantined")
    if observer_shutdown and observer_shutdown.get("source_mode") != "processed_websocket":
        errors.append("shutdown report does not identify the processed-websocket paper path")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="./data")
    args = parser.parse_args()
    recovery_rows = read_jsonl(os.path.join(args.data_dir, "sniper_forward_recovery_shutdown_sniper.jsonl"))
    if not recovery_rows:
        raise SystemExit("No confirmed-slot recovery shutdown report exists")
    dispatch_rows = read_jsonl(os.path.join(args.data_dir, "sniper_four_lane_dispatch_sniper.jsonl"))

    observer_rows = []
    for path in glob.glob(os.path.join(args.data_dir, "four_lane_observer_at_shutdown*.jsonl")):
        observer_rows.extend(read_jsonl(path))
    observer_shutdown = observer_rows[-1] if observer_rows else {}
    processed_event_rows = read_jsonl(os.path.join(args.data_dir, "sniper_processed_events_sniper.jsonl"))

    feed_telemetry = read_jsonl(os.path.join(args.data_dir, "sniper_feed_telemetry_sniper.jsonl"))
    warnings = quality_warnings(recovery_rows[-1], feed_telemetry)
    errors = quality_errors(recovery_rows[-1], dispatch_rows, observer_shutdown, processed_event_rows)
    for warning in warnings:
        print(f"::warning::Canonical recovery audit: {warning}")
    if errors:
        for error in errors:
            print(f"::error::{error}")
        raise SystemExit("Processed-feed paper integrity gate failed; artifact is retained for diagnosis")

    print(
        f"Processed-feed paper integrity passed: {len([r for r in dispatch_rows if r.get('source_mode') == 'processed_websocket'])} "
        "transactions reached the four-lane observer. Canonical recovery warnings, if any, do not backdate or block paper decisions."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
