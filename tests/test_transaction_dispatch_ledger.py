import json

import pytest

from pumpbot.transaction_dispatch_ledger import TransactionDispatchLedger


def test_claim_complete_duplicate_and_restart(tmp_path):
    path = str(tmp_path / "ledger.json")
    ledger = TransactionDispatchLedger(path)
    payload = [{"kind": "trade", "mint": "m"}]
    assert ledger.claim("sig", payload) == "claimed"
    ledger.complete("sig", payload)
    restored = TransactionDispatchLedger(path)
    assert restored.claim("sig", payload) == "completed"


def test_uncertain_claim_after_restart_is_fail_closed(tmp_path):
    path = str(tmp_path / "ledger.json")
    payload = {"events": [1, 2]}
    ledger = TransactionDispatchLedger(path)
    assert ledger.claim("sig", payload) == "claimed"
    restored = TransactionDispatchLedger(path)
    # Restart converts the ambiguous claim into persisted quarantine.
    assert restored.claim("sig", payload) == "quarantined"
    again = TransactionDispatchLedger(path)
    assert again.claim("sig", payload) == "quarantined"


def test_payload_conflict_is_persisted(tmp_path):
    path = str(tmp_path / "ledger.json")
    ledger = TransactionDispatchLedger(path)
    assert ledger.claim("sig", {"a": 1}) == "claimed"
    assert ledger.claim("sig", {"a": 2}) == "conflict"
    assert TransactionDispatchLedger(path).claim("sig", {"a": 1}) == "conflict"


def test_capacity_exhaustion_fails_closed(tmp_path):
    ledger = TransactionDispatchLedger(str(tmp_path / "ledger.json"), capacity=1)
    assert ledger.claim("one", {}) == "claimed"
    assert ledger.claim("two", {}) == "capacity_exhausted"


def test_invalid_snapshot_rejected(tmp_path):
    path = str(tmp_path / "ledger.json")
    with open(path, "w") as f:
        json.dump({"schema_version": 99, "records": {}}, f)
    with pytest.raises(ValueError):
        TransactionDispatchLedger(path)
