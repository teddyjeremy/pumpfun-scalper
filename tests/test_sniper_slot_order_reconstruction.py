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

    result = _load_extra_targets("run17", str(candidate), str(open_positions))
    assert result == {101: {"CandidateMint"}, 102: {"CandidateMint", "OpenMint"}}


def test_load_extra_targets_expands_old_boundary_reports_and_filters_session(tmp_path):
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps({
        "results": [
            {"run": "run15", "mint": "MintA", "previous_slot": 100, "next_slot": 102},
            {"run": "run17", "mint": "MintB", "previous_slot": 200, "next_slot": 201},
            {"run": "run15", "mint": "MintC", "derivation_error": "missing boundary"},
        ]
    }), encoding="utf-8")

    result = _load_extra_targets("run15", str(path))

    assert result == {100: {"MintA"}, 101: {"MintA"}, 102: {"MintA"}}


def test_load_extra_targets_returns_empty_for_session_without_gaps(tmp_path):
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps({"results": []}), encoding="utf-8")

    assert _load_extra_targets("run16", str(path)) == {}
