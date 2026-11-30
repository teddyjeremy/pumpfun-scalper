"""Forward-only bridge contract for four isolated paper strategy adapters.

Adapters inspect canonical transaction summaries and may emit paper Intent objects.
Intents emitted for a transaction are submitted *after* that transaction has been
applied to existing orders, preventing same-event signal/fill look-ahead.
This module is paper-only and contains no signing or submission code.
"""
from __future__ import annotations

from dataclasses import asdict
from typing import Callable, Iterable

from .forward_paper_exec import ForwardPaperExecutionCoordinator
from .live_exec_sim import Intent, VirtualWallet

Adapter = Callable[[dict], Iterable[Intent] | None]


class FourLanePaperObserver:
    """Run four version-pinned signal adapters against one causal event stream."""

    REQUIRED_LANES = ("A", "B", "C", "D")
    SCHEMA_VERSION = 2

    def __init__(self, adapters: dict[str, Adapter], wallets: dict[str, VirtualWallet]):
        if set(adapters) != set(self.REQUIRED_LANES) or set(wallets) != set(self.REQUIRED_LANES):
            raise ValueError("observer requires exactly four named lanes: A, B, C, D")
        if any(wallets[k].lane != k for k in self.REQUIRED_LANES):
            raise ValueError("wallet lane identifiers must match observer lanes")
        if not all(callable(adapters[k]) for k in self.REQUIRED_LANES):
            raise ValueError("each lane adapter must be callable")
        self.adapters = dict(adapters)
        self.coordinator = ForwardPaperExecutionCoordinator(wallets)
        self.sequence = 0
        self.last_slot = 0
        self.last_received_ms = 0
        self.poisoned = False
        self.poison_reason = None

    def process_transaction(self, summary: dict, events, signature: str, slot: int, received_ms: int):
        if self.poisoned:
            raise RuntimeError(f"observer is quarantined after prior adapter failure: {self.poison_reason}")
        if not isinstance(summary, dict) or summary.get("signature") != signature:
            raise ValueError("summary must match transaction signature")
        if isinstance(slot, bool) or not isinstance(slot, int) or slot <= 0:
            raise ValueError("slot must be a positive integer")
        if isinstance(received_ms, bool) or not isinstance(received_ms, int) or received_ms < 0:
            raise ValueError("received_ms must be nonnegative")
        if slot < self.last_slot or received_ms < self.last_received_ms:
            raise ValueError("observer refuses nonchronological input")
        # First resolve any orders that were already pending before this event.
        result = self.coordinator.process_transaction(events, signature, slot, received_ms)
        # Duplicate/conflicting signatures must never rerun strategy callbacks.
        if result.get("status") != "applied":
            return {"execution": result, "sequence": self.sequence,
                    "submitted": [], "rejected": []}
        self.sequence += 1
        self.last_slot, self.last_received_ms = slot, received_ms
        submitted, rejected = [], []
        # Signals are evaluated only after this event has been consumed by execution.
        # Therefore an adapter-created intent cannot fill on its signal transaction.
        for lane in self.REQUIRED_LANES:
            try:
                intents = self.adapters[lane](summary)
            except Exception as exc:
                # Do not silently continue with a partially functioning lane.
                self.poisoned = True
                self.poison_reason = f"lane {lane}: {type(exc).__name__}"
                raise RuntimeError(f"strategy adapter {lane} failed; observer quarantined") from exc
            if intents is None:
                continue
            for intent in intents:
                try:
                    if not isinstance(intent, Intent):
                        raise TypeError(f"adapter {lane} emitted a non-Intent")
                    if intent.lane != lane:
                        raise ValueError(f"adapter {lane} emitted intent for lane {intent.lane}")
                    if intent.created_ms != received_ms or intent.delay_ms < 1:
                        raise ValueError("intent must use current receive time and at least 1ms delay")
                except Exception as exc:
                    self.poisoned = True
                    self.poison_reason = f"lane {lane}: {type(exc).__name__}"
                    raise RuntimeError(f"adapter {lane} contract violation; observer quarantined") from exc
                if not self.coordinator.submit(intent):
                    rejected.append({"lane": lane, "mint": intent.mint, "side": intent.side})
                else:
                    submitted.append(asdict(intent))
        return {"execution": result, "sequence": self.sequence,
                "submitted": submitted, "rejected": rejected}

    def snapshot(self):
        return {"schema_version": self.SCHEMA_VERSION, "sequence": self.sequence,
                "last_slot": self.last_slot, "last_received_ms": self.last_received_ms,
                "poisoned": self.poisoned, "poison_reason": self.poison_reason,
                "coordinator": self.coordinator.snapshot()}

    @classmethod
    def from_snapshot(cls, state, adapters: dict[str, Adapter]):
        expected_v1 = {"schema_version", "sequence", "last_slot", "last_received_ms", "coordinator"}
        expected_v2 = expected_v1 | {"poisoned", "poison_reason"}
        if not isinstance(state, dict) or state.get("schema_version") not in (1, cls.SCHEMA_VERSION):
            raise ValueError("invalid observer snapshot")
        if set(state) != (expected_v1 if state["schema_version"] == 1 else expected_v2):
        coordinator = ForwardPaperExecutionCoordinator.from_snapshot(state["coordinator"])
        obj = cls(adapters, coordinator.wallets)
        for name in ("sequence", "last_slot", "last_received_ms"):
            value = state[name]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("invalid observer checkpoint")
            setattr(obj, name, value)
        if state["schema_version"] == 2:
            if not isinstance(state["poisoned"], bool):
                raise ValueError("invalid quarantine checkpoint")
            if state["poisoned"] and not isinstance(state["poison_reason"], str):
                raise ValueError("quarantine reason missing")
            obj.poisoned = state["poisoned"]
            obj.poison_reason = state["poison_reason"]
        return obj
