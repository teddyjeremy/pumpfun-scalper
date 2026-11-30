"""Fail-closed chronological recovery barrier primitives.

This module deliberately does not declare chain coverage: callers must obtain
confirmed produced-slot discovery before releasing a buffered later slot.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class SlotOrderingBarrier:
    """Tracks a bounded set of discovered slots and unresolved range barriers."""
    max_buffer: int = 4096
    buffered: set[int] = field(default_factory=set)
    barriers: set[tuple[int, int]] = field(default_factory=set)
    failed_ranges: set[tuple[int, int]] = field(default_factory=set)

    def add_slot(self, slot: int) -> None:
        if isinstance(slot, bool) or not isinstance(slot, int) or slot <= 0:
            raise ValueError("slot must be a positive integer")
        if slot not in self.buffered and len(self.buffered) >= self.max_buffer:
            raise OverflowError("ordering buffer limit reached")
        self.buffered.add(slot)

    def begin_range(self, start: int, end: int) -> None:
        if (isinstance(start, bool) or isinstance(end, bool) or not isinstance(start, int)
                or not isinstance(end, int) or start <= 0 or end < start):
            raise ValueError("invalid range")
        self.barriers.add((start, end))

    def finish_range(self, start: int, end: int, produced: list[int]) -> None:
        key = (start, end)
        if key not in self.barriers:
            raise ValueError("range barrier not registered")
        valid = sorted(set(produced))
        if any(isinstance(s, bool) or not isinstance(s, int) or s < start or s > end for s in valid):
            raise ValueError("discovered slot outside range")
        for slot in valid:
            self.add_slot(slot)
        self.barriers.discard(key)
        self.failed_ranges.discard(key)

    def fail_range(self, start: int, end: int) -> None:
        key = (start, end)
        if key not in self.barriers:
            raise ValueError("range barrier not registered")
        self.failed_ranges.add(key)

    def ready(self, slot: int) -> bool:
        """Fail closed if any unresolved range could precede this slot."""
        return not any(start <= slot for start, _ in self.barriers)

    def pop_next(self) -> int | None:
        if not self.buffered:
            return None
        candidate = min(self.buffered)
        if not self.ready(candidate):
            return None
        self.buffered.remove(candidate)
        return candidate

    @property
    def safe(self) -> bool:
        return not self.barriers and not self.failed_ranges
