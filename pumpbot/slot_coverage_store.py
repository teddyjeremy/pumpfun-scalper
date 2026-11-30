"""Crash-safe confirmed-slot coverage journal (paper-only recovery).

A slot is covered only after caller records it as fully dispatched. Failed,
quarantined, or unknown slots do not advance the contiguous watermark.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path


class SlotCoverageStore:
    STATES = {"complete", "unresolved", "quarantined"}

    def __init__(self, path: str):
        self.path = Path(path)
        self.slots: dict[int, str] = {}
        self.watermark: int | None = None
        self._load()

    def _load(self):
        if not self.path.exists():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if payload.get("schema") != 1 or not isinstance(payload.get("slots"), dict):
                raise ValueError("invalid coverage journal schema")
            parsed = {}
            for key, state in payload["slots"].items():
                slot = int(key)
                if slot <= 0 or state not in self.STATES:
                    raise ValueError("invalid slot coverage entry")
                parsed[slot] = state
            wm = payload.get("watermark")
            if wm is not None and (isinstance(wm, bool) or not isinstance(wm, int) or wm <= 0):
                raise ValueError("invalid watermark")
            self.slots, self.watermark = parsed, wm
            self._recompute()
        except Exception as exc:
            raise RuntimeError(f"coverage journal corrupt: {exc}") from exc

    def _recompute(self):
        # Watermark is a monotonic contiguous completion boundary only. It never
        # jumps across an unresolved/quarantined slot or an unrecorded gap.
        if not self.slots:
            self.watermark = None
            return
        complete = sorted(s for s, state in self.slots.items() if state == "complete")
        candidate = self.watermark or (complete[0] - 1 if complete else None)
        if candidate is None:
            return
        while self.slots.get(candidate + 1) == "complete":
            candidate += 1
        self.watermark = candidate if candidate > 0 else None

    def record(self, slot: int, state: str):
        if isinstance(slot, bool) or not isinstance(slot, int) or slot <= 0:
            raise ValueError("slot must be a positive integer")
        if state not in self.STATES:
            raise ValueError("invalid slot state")
        old = self.slots.get(slot)
        if old == "complete" and state != "complete":
            raise ValueError("completed coverage cannot be downgraded")
        if old == "quarantined" and state == "complete":
            raise ValueError("quarantined slot requires explicit external resolution")
        self.slots[slot] = state
        self._recompute()
        self._save()

    def resolve_quarantine(self, slot: int):
        if self.slots.get(slot) != "quarantined":
            raise ValueError("slot is not quarantined")
        self.slots[slot] = "unresolved"
        self._save()

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"schema": 1, "watermark": self.watermark,
                   "slots": {str(k): self.slots[k] for k in sorted(self.slots)}}
        fd, temp = tempfile.mkstemp(prefix=self.path.name + ".", suffix=".tmp",
                                    dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, self.path)
            try:
                directory_fd = os.open(str(self.path.parent), os.O_RDONLY)
                try: os.fsync(directory_fd)
                finally: os.close(directory_fd)
            except OSError:
                pass
        finally:
            if os.path.exists(temp):
                os.unlink(temp)

    def unresolved(self):
        return sorted(slot for slot, state in self.slots.items() if state != "complete")

    def snapshot(self):
        return {"watermark": self.watermark, "slots": dict(self.slots),
                "unresolved_slots": self.unresolved()}
