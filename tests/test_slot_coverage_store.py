import json
import pytest
from pumpbot.slot_coverage_store import SlotCoverageStore


def test_watermark_advances_only_contiguous_complete_and_persists(tmp_path):
    path = tmp_path / "coverage.json"
    store = SlotCoverageStore(str(path))
    store.record(10, "complete")
    store.record(12, "complete")
    assert store.watermark == 10
    store.record(11, "complete")
    assert store.watermark == 12
    restored = SlotCoverageStore(str(path))
    assert restored.watermark == 12
    assert restored.slots == {10: "complete", 11: "complete", 12: "complete"}


def test_unresolved_and_quarantine_block_watermark(tmp_path):
    store = SlotCoverageStore(str(tmp_path / "coverage.json"))
    store.record(20, "complete")
    store.record(21, "quarantined")
    store.record(22, "complete")
    assert store.watermark == 20
    assert store.unresolved() == [21]
    with pytest.raises(ValueError):
        store.record(21, "complete")


def test_no_watermark_jump_over_unrecorded_slot(tmp_path):
    store = SlotCoverageStore(str(tmp_path / "coverage.json"))
    store.record(4, "complete")
    store.record(6, "complete")
    assert store.watermark == 4


def test_corrupt_journal_fails_closed(tmp_path):
    path = tmp_path / "coverage.json"
    path.write_text('{"schema":99,"slots":{}}')
    with pytest.raises(RuntimeError):
        SlotCoverageStore(str(path))


def test_failed_ranges_persist_and_clear_independently(tmp_path):
    path = tmp_path / "coverage.json"
    store = SlotCoverageStore(str(path))
    store.add_failed_range(30, 32)
    store.add_failed_range(40, 41)
    restored = SlotCoverageStore(str(path))
    assert restored.failed_ranges == {(30, 32), (40, 41)}
    restored.clear_failed_range(30, 32)
    again = SlotCoverageStore(str(path))
    assert again.failed_ranges == {(40, 41)}


def test_schema_one_journal_migrates_in_memory_with_empty_ranges(tmp_path):
    path = tmp_path / "coverage.json"
    path.write_text(json.dumps({"schema": 1, "watermark": 5, "slots": {"5": "complete"}}))
    store = SlotCoverageStore(str(path))
    assert store.failed_ranges == set()
    store.add_failed_range(6, 7)
    migrated = json.loads(path.read_text())
    assert migrated["schema"] == 2
    assert migrated["failed_ranges"] == [[6, 7]]


def test_invalid_failed_range_data_fails_closed(tmp_path):
    path = tmp_path / "coverage.json"
    path.write_text(json.dumps({"schema": 2, "watermark": None, "slots": {},
                                "failed_ranges": [[5, 4]]}))
    with pytest.raises(RuntimeError):
        SlotCoverageStore(str(path))
