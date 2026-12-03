import json

from scripts.sniper_four_lane_replay import replay


def _write_jsonl(path, rows):
    path.write_text(
        "".join(json.dumps(row) + "\n" for row in rows),
        encoding="utf-8",
    )


def test_replay_reports_each_missing_input_class(tmp_path):
    data = tmp_path / "data"
    report = tmp_path / "report"
    data.mkdir()
    (data / "sol_usd_snapshot.json").write_text(
        json.dumps({"sol_usd": 100.0}), encoding="utf-8"
    )
    _write_jsonl(data / "sniper_transactions_sniper.jsonl", [
        {"signature": "summary-only", "mint": "M"},
    ])
    _write_jsonl(data / "sniper_canonical_events_sniper.jsonl", [])
    _write_jsonl(data / "sniper_four_lane_dispatch_sniper.jsonl", [
        {
            "signature": "no-inputs", "execution_status": "applied",
            "observer_sequence": 1, "dispatch_slot": 1,
            "dispatch_received_ms": 100,
        },
        {
            "signature": "summary-only", "execution_status": "applied",
            "observer_sequence": 2, "dispatch_slot": 2,
            "dispatch_received_ms": 200,
        },
    ])

    result = replay(str(data), str(report))

    assert result["input_coverage"]["applied_dispatch_records"] == 2
    assert result["input_coverage"]["usable_dispatch_records"] == 0
    assert result["input_coverage"]["records_missing_any_required_input"] == 2
    assert result["skipped"]["missing_canonical_events"] == 2
    assert result["skipped"]["missing_replay_inputs"] == 2
    assert result["skipped"]["missing_transaction_summaries"] == 1
    assert result["skipped"].get("invalid_or_missing_dispatch_slot", 0) == 0
    assert result["skipped"].get("missing_dispatch_receive_timestamp", 0) == 0
