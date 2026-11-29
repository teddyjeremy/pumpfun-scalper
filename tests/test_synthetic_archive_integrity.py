"""Synthetic-only archive integrity tests; no network or trading interfaces."""
import hashlib
import json

def canonical_json_bytes(records):
    return (json.dumps(records, sort_keys=True, separators=(",", ":")) + "\n").encode()

def test_synthetic_archive_hash_is_reproducible():
    fixture=[{"slot":1,"signature":"synthetic-1","event_type":"fixture"}]
    first=canonical_json_bytes(fixture)
    second=canonical_json_bytes(fixture)
    assert first == second
    assert hashlib.sha256(first).hexdigest()==hashlib.sha256(second).hexdigest()

def test_archive_hash_detects_byte_change():
    original=b'{"fixture":"A"}\n'
    altered=b'{"fixture":"B"}\n'
    assert hashlib.sha256(original).digest()!=hashlib.sha256(altered).digest()

def test_jsonl_roundtrip_synthetic_fixture():
    records=[{"fixture":True,"sequence":1},{"fixture":True,"sequence":2}]
    encoded=b"".join(json.dumps(r,sort_keys=True).encode()+b"\n" for r in records)
    parsed=[json.loads(line) for line in encoded.decode().splitlines()]
    assert parsed==records

def test_partial_line_is_detectable():
    complete=b'{"fixture":1}\n'
    partial=b'{"fixture":'
    assert complete.endswith(b"\n")
    assert not partial.endswith(b"\n")
