# Offline synthetic archive validation

This change adds tests for generic archive integrity concepts using synthetic fixture data only. It does not ingest real feed data, perform network observation, evaluate strategies, or model orders/fills.

Tests demonstrate:
- deterministic JSON serialization of fixture records
- SHA-256 reproducibility for the same serialized fixture
- hash mismatch when archive bytes change
- JSON Lines round-trip parsing
- identification of an incomplete final JSONL line

These tests are primitives and examples, not a production archive writer or deployment-ready storage system. They make no claim about completeness, data quality, performance, or trading results.
