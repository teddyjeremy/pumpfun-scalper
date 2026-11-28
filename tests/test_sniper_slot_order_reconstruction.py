import json

from scripts.sniper_slot_order_reconstruction import load_candidate_gap_targets


def test_candidate_gap_targets_expand_intermediate_slots_and_filter_run(tmp_path):
    path = tmp_path / "candidate_gaps.json"
    path.write_text(json.dumps({
        "results": [
            {
                "run": "run15", "mint": "MintA",
                "previous_slot": 100, "next_slot": 102,
            },
            {
                "run": "run17", "mint": "MintB",
                "previous_slot": 200, "next_slot": 201,
            },
            {
                "run": "run15", "mint": "MintC",
                "derivation_error": "missing boundary",
            },
        ]
    }), encoding="utf-8")

    result = load_candidate_gap_targets(str(path), "run15")

    assert result == {
        100: {"MintA"},
        101: {"MintA"},
        102: {"MintA"},
    }


def test_candidate_gap_targets_returns_empty_mapping_for_session_without_gaps(tmp_path):
    path = tmp_path / "candidate_gaps.json"
    path.write_text(json.dumps({"results": []}), encoding="utf-8")

    assert load_candidate_gap_targets(str(path), "run16") == {}
