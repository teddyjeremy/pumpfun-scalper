import json

from scripts.sniper_slot_order_reconstruction import _load_extra_targets


def test_load_extra_targets_merges_candidate_and_open_position_audits(tmp_path):
    candidate = tmp_path / "candidate.json"
    open_positions = tmp_path / "open.json"
    candidate.write_text(json.dumps({
        "results": [
            {"run": "run17", "mint": "CandidateMint",
             "slots": [{"slot": 101}, {"slot": 102}]},
            {"run": "run15", "mint": "OtherRunMint",
             "slots": [{"slot": 201}]},
        ]
    }), encoding="utf-8")
    open_positions.write_text(json.dumps({
        "results": [
            {"run": "run17", "mint": "OpenMint", "slot": 102},
            {"run": "run15", "mint": "OtherOpenMint", "slot": 202},
        ]
    }), encoding="utf-8")

    result = _load_extra_targets("run17", [str(candidate)], str(open_positions))
    assert result == {101: {"CandidateMint"}, 102: {"CandidateMint", "OpenMint"}}


def test_load_extra_targets_expands_older_boundary_reports(tmp_path):
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps({
        "results": [
            {"run": "run15", "mint": "MintA", "previous_slot": 100, "next_slot": 102},
            {"run": "run17", "mint": "MintB", "previous_slot": 200, "next_slot": 201},
        ]
    }), encoding="utf-8")

    assert _load_extra_targets("run15", [str(path)]) == {
        100: {"MintA"}, 101: {"MintA"}, 102: {"MintA"}
    }


def test_load_extra_targets_expands_open_position_to_all_later_observed_slots(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    transactions = [
        {"mint": "OpenMint", "observation_sequence": 99, "slot": 500},
        {"mint": "OpenMint", "observation_sequence": 100, "slot": 501},
        {"mint": "OtherMint", "observation_sequence": 110, "slot": 502},
        {"mint": "OpenMint", "observation_sequence": 120, "slot": 503},
        {"mint": "OpenMint", "observation_sequence": 130, "slot": 503},
    ]
    (data_dir / "sniper_transactions_sniper.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in transactions), encoding="utf-8"
    )
    simulation = tmp_path / "simulation.json"
    simulation.write_text(json.dumps({
        "results": {
            "run17": {
                "summary": {
                    "open_position_at_capture_end": {
                        "mint": "OpenMint",
                        "entry_fill_sequence": 100,
                    }
                }
            }
        }
    }), encoding="utf-8")

    result = _load_extra_targets(
        "run17", simulation_json_path=str(simulation), data_dir=str(data_dir)
    )

    assert result == {501: {"OpenMint"}, 503: {"OpenMint"}}


def test_load_extra_targets_merges_multiple_candidate_audit_files(tmp_path):
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    first.write_text(json.dumps({
        "results": [{"run": "run15", "mint": "MintA", "slots": [{"slot": 10}]}]
    }), encoding="utf-8")
    second.write_text(json.dumps({
        "results": [{"run": "run15", "mint": "MintB", "slots": [{"slot": 11}]}]
    }), encoding="utf-8")

    result = _load_extra_targets("run15", [str(first), str(second)])

    assert result == {10: {"MintA"}, 11: {"MintB"}}
