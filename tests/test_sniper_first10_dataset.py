import json

from scripts.sniper_first10_dataset import build_dataset


def _write(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def test_first10_dataset_keeps_all_launches_and_separates_outcome_tape(tmp_path):
    data, out = tmp_path / "data", tmp_path / "dataset"
    data.mkdir()
    _write(data / "sniper_launches_sniper.jsonl", [
        {"mint": "M1", "created_at": 100, "symbol": "ONE"},
        {"mint": "M2", "created_at": 100, "symbol": "TWO"},
    ])
    _write(data / "sniper_tape_sniper.jsonl", [
        {"mint": "M1", "t_plus": 2, "side": "buy", "trader": "W1"},
        {"mint": "M1", "t_plus": 12, "side": "sell", "trader": "W2"},
    ])
    _write(data / "sniper_canonical_events_sniper.jsonl", [
        {"mint": "M1", "payload": {"mint": "M1", "timestamp": 102}, "slot": 1},
        {"mint": "M1", "payload": {"mint": "M1", "timestamp": 111}, "slot": 2},
    ])

    result = build_dataset(str(data), str(out))
    launches = [json.loads(x) for x in (out / "launches.jsonl").read_text().splitlines()]
    first10 = [json.loads(x) for x in (out / "first10_events.jsonl").read_text().splitlines()]
    outcome = [json.loads(x) for x in (out / "outcome_tape.jsonl").read_text().splitlines()]

    assert result["launch_count"] == 2
    assert [x["mint"] for x in launches] == ["M1", "M2"]
    assert len(first10) == 1
    assert first10[0]["t_plus_seconds"] == 2
    assert len(outcome) == 2
    assert launches[1]["first10_canonical_event_count"] == 0
    assert launches[0]["first10_window_coverage_proven"] is False
    assert result["coverage_is_independently_proven"] is False
    assert json.loads((out / "manifest.json").read_text())["files_sha256"]["first10_events.jsonl"]
