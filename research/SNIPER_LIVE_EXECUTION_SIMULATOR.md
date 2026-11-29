

## Canonical dataset integrity audit

`pumpbot/sniper_dataset_audit.py` provides an integrity-only summary of canonical event record lists: duplicate identities, provenance labels, timestamp metadata, provider coverage counts, missing transaction indices, and slot ranges. It does not infer missing events, repair records, establish provider completeness, reorder events, evaluate strategies, or produce trading recommendations. Flags are counts, not a quality score. See `tests/test_sniper_dataset_audit.py`.
