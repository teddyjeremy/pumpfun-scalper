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
