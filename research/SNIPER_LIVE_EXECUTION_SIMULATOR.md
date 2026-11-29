

## Canonical event schema

`pumpbot/sniper_canonical.py` normalizes event envelopes, validates metadata, labels provenance, and exposes a deterministic partial ordering key. Forward observations require receive/observation time; delayed recovery and offline imports are non-causal regardless of supplied flags. Unknown transaction indices sort after known indices within a slot but the key is not proof of chain ordering or completeness. Data contract only; it does not replace transaction decoding, provider reconciliation, or strategy processing.
