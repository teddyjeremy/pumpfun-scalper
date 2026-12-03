import json

from scripts.sniper_four_lane_replay import replay


def _write_jsonl(path, rows):
    path.write_text(
        "".join(json.dumps(row) + "\n" for row in rows),
        encoding="utf-8",
    )


def test_replay_separates_noncandidate_dispatches_from_missing_inputs(tmp_path):
    data = tmp_path / "data"
    report = tmp_path / "report"
    data.mkdir()
    (data / "sol_usd_snapshot.json").write_text(
        json.dumps({"sol_usd": 100.0}), encoding="utf-8"
    )
    _write_jsonl(data / "sniper_launches_sniper.jsonl", [
        {"mint": "M", "created_at": 100, "creator": "creator", "quote_mint": "SOL", "symbol": "M"},
    ])
    _write_jsonl(data / "sniper_transactions_sniper.jsonl", [])
    _write_jsonl(data / "sniper_canonical_events_sniper.jsonl", [
        {
            "signature": "create-only", "event_index": 0, "event_type": "create",
            "payload": {"mint": "M", "timestamp": 100},
        },
        {
            "signature": "tracked-trade-no-summary", "event_index": 0, "event_type": "trade",
            "payload": {
                "mint": "M", "timestamp": 101, "user": "buyer",
                "is_buy": True, "sol_amount": 600000000, "token_amount": 1000000,
                "virtual_sol_reserves": 100000000000, "virtual_token_reserves": 1000000000,
            },
        },
    ])
    _write_jsonl(data / "sniper_four_lane_dispatch_sniper.jsonl", [
        {"signature": "no-inputs", "execution_status": "applied",
         "observer_sequence": 1, "dispatch_slot": 1, "dispatch_received_ms": 100},
        {"signature": "create-only", "execution_status": "applied",
         "observer_sequence": 2, "dispatch_slot": 2, "dispatch_received_ms": 200},
        {"signature": "tracked-trade-no-summary", "execution_status": "applied",
         "observer_sequence": 3, "dispatch_slot": 3, "dispatch_received_ms": 300},
    ])

    result = replay(str(data), str(report))

    assert result["input_coverage"]["applied_dispatch_records"] == 3
    assert result["input_coverage"]["usable_dispatch_records"] == 0
    assert result["input_coverage"]["records_missing_any_required_input"] == 2
    assert result["input_coverage"]["dispatches_without_tracked_launch_trade_event"] == 1
    assert result["input_coverage"]["dispatches_missing_transaction_summary_for_tracked_trade"] == 1
    assert result["skipped"]["missing_canonical_events"] == 1
    assert result["skipped"]["no_tracked_launch_trade_event"] == 1
    assert result["skipped"]["missing_transaction_summaries"] == 1
    assert result["skipped"]["missing_replay_inputs"] == 2
