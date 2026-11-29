"""Forward processed-feed to confirmed-block event recovery.

Notifications are only wake-up/observation hints. Strategy callbacks receive
canonical events decoded from confirmed blocks, never the processed log payload.
This module is paper/research infrastructure and never submits transactions.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from collections import OrderedDict
from typing import Callable

from .events import events_from_transaction


class ForwardSlotRecovery:
    """Bounded asynchronous slot coordinator for canonical confirmed events."""

    def __init__(
        self,
        api_key: str,
        dispatch: Callable,
        telemetry: Callable | None = None,
        *,
        fetcher: Callable | None = None,
        max_pending_slots: int = 256,
        retained_signatures: int = 50_000,
        retained_slots: int = 10_000,
        max_fetch_attempts: int = 3,
        retry_base_seconds: float = 0.25,
        slot_range_fetcher: Callable | None = None,
        continuity_state_path: str | None = None,
        initial_watermark: int | None = None,
        recovery_state_path: str | None = None,
    ):
        if (max_pending_slots < 1 or retained_signatures < 1 or retained_slots < 1
                or max_fetch_attempts < 1 or retry_base_seconds < 0):
            raise ValueError("recovery bounds and retry settings must be valid")
        if fetcher is None:
            from .slot_order import fetch_confirmed_block
            fetcher = fetch_confirmed_block
        if initial_watermark is not None and (isinstance(initial_watermark, bool) or not isinstance(initial_watermark, int) or initial_watermark < 0):
            raise ValueError("initial watermark must be a non-negative integer")
        if slot_range_fetcher is None:
            from .slot_order import fetch_confirmed_slots
            slot_range_fetcher = fetch_confirmed_slots
        self.slot_range_fetcher = slot_range_fetcher
        self.continuity_state_path = continuity_state_path
        self.watermark = initial_watermark
        self.reconciliation_lock = asyncio.Lock()
        if continuity_state_path and os.path.exists(continuity_state_path):
            with open(continuity_state_path, "r", encoding="utf-8") as state_file:
                saved = json.load(state_file)
            saved_wm = saved.get("watermark")
            if isinstance(saved_wm, int) and not isinstance(saved_wm, bool) and saved_wm >= 0:
                if self.watermark is None or saved_wm > self.watermark:
                    self.watermark = saved_wm
        self.recovery_state_path = recovery_state_path or (continuity_state_path + ".ledger.json" if continuity_state_path else None)
        self.dispatched_signatures: set[str] = set()
        self.quarantined_slots: set[int] = set()
        self.completed_slots: set[int] = set()
        self.unresolved_slots: set[int] = set()
        self.coverage_ranges: list[dict] = []
        if self.recovery_state_path and os.path.exists(self.recovery_state_path):
            with open(self.recovery_state_path, "r", encoding="utf-8") as ledger_file:
                ledger = json.load(ledger_file)
            self.dispatched_signatures.update(str(x) for x in ledger.get("dispatched_signatures", []))
            self.quarantined_slots.update(int(x) for x in ledger.get("quarantined_slots", []))
            self.completed_slots.update(int(x) for x in ledger.get("completed_slots", []))
            self.unresolved_slots.update(int(x) for x in ledger.get("unresolved_slots", []))
            self.coverage_ranges.extend(ledger.get("coverage_ranges", []))
        self.api_key = api_key
        self.dispatch = dispatch
        self.telemetry = telemetry
        self.fetcher = fetcher
        self.queue: asyncio.Queue[int] = asyncio.Queue(maxsize=max_pending_slots)
        self.pending_slots: set[int] = set()
        self.in_flight_slot: int | None = None
        self.observations: OrderedDict[str, dict] = OrderedDict()
        self.processed_slots: OrderedDict[int, bool] = OrderedDict()
        self.retained_signatures = retained_signatures
        self.retained_slots = retained_slots
        self.max_fetch_attempts = max_fetch_attempts
        self.retry_base_seconds = retry_base_seconds
        self.stats = {
            "notifications": 0, "slots_queued": 0, "slots_recovered": 0,
            "transactions_dispatched": 0, "events_dispatched": 0,
            "fetch_failures": 0, "fetch_retry_attempts": 0,
            "terminal_fetch_failures": 0, "dispatch_failures": 0, "missing_slot": 0,
            "queue_overflow": 0, "late_notifications": 0,
        }
        self.stopping = False

    def _emit(self, status: str, **fields):
        if self.telemetry:
            self.telemetry({
                "status": status, "at_ms": int(time.time() * 1000),
                "component": "forward_slot_recovery", **fields,
            })

    def enqueue(self, events, signature, slot, received_at, source_endpoint=""):
        """Synchronous, non-blocking feed callback. Processed events are not dispatched."""
        self.stats["notifications"] += 1
        if isinstance(slot, bool) or not isinstance(slot, int) or slot <= 0:
            self.stats["missing_slot"] += 1
            self._emit("notification_missing_slot", signature=signature)
            return
        if not signature:
            self._emit("notification_missing_signature", slot=slot)
            return
        self.observations[str(signature)] = {
            "received_at": float(received_at),
            "source_endpoint": str(source_endpoint or ""),
        }
        self.observations.move_to_end(str(signature))
        while len(self.observations) > self.retained_signatures:
            self.observations.popitem(last=False)

        if slot in self.processed_slots:
            self.stats["late_notifications"] += 1
            self._emit("notification_for_already_recovered_slot",
                       slot=slot, signature=str(signature))
            return
        if slot in self.pending_slots:
            return
        try:
            self.queue.put_nowait(slot)
        except asyncio.QueueFull:
            self.stats["queue_overflow"] += 1
            self.unresolved_slots.add(slot)
            self._save_recovery_ledger()
            self._emit("slot_queue_overflow", slot=slot, signature=str(signature),
                       action="not_dispatched")
            return
        self.pending_slots.add(slot)
        self.stats["slots_queued"] += 1
        self._emit("slot_queued", slot=slot)

    async def _fetch(self, slot: int) -> dict:
        """Retry transient block-fetch errors with a bounded exponential delay."""
        last_error = None
        for attempt in range(1, self.max_fetch_attempts + 1):
            try:
                return await asyncio.to_thread(
                    self.fetcher, slot, self.api_key, delay_seconds=0
                )
            except Exception as exc:
                last_error = exc
                if attempt >= self.max_fetch_attempts:
                    break
                self.stats["fetch_retry_attempts"] += 1
                delay = self.retry_base_seconds * (2 ** (attempt - 1))
                self._emit("confirmed_block_fetch_retry", slot=slot,
                           attempt=attempt, next_delay_seconds=delay,
                           error_type=type(exc).__name__, error=str(exc))
                if delay:
                    await asyncio.sleep(delay)
        raise last_error

    def _save_recovery_ledger(self):
        if not self.recovery_state_path:
            return
        os.makedirs(os.path.dirname(os.path.abspath(self.recovery_state_path)), exist_ok=True)
        tmp = self.recovery_state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"dispatched_signatures": sorted(self.dispatched_signatures), "quarantined_slots": sorted(self.quarantined_slots), "completed_slots": sorted(self.completed_slots), "unresolved_slots": sorted(self.unresolved_slots), "coverage_ranges": self.coverage_ranges[-1000:], "updated_ms": int(time.time()*1000)}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.recovery_state_path)

    def _save_watermark(self):
        if not self.continuity_state_path or self.watermark is None:
            return
        os.makedirs(os.path.dirname(os.path.abspath(self.continuity_state_path)), exist_ok=True)
        tmp = self.continuity_state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"watermark": self.watermark, "updated_ms": int(time.time()*1000)}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.continuity_state_path)

    async def reconcile_range(self, end_slot: int):
        """Sequentially reconcile produced slots from the watermark through end_slot."""
        async with self.reconciliation_lock:
            if self.watermark is None:
                raise RuntimeError("continuity watermark must be explicitly initialized")
            if isinstance(end_slot, bool) or not isinstance(end_slot, int) or end_slot < self.watermark:
                raise ValueError("end slot must be >= watermark")
            if end_slot == self.watermark:
                return {"from_slot": self.watermark, "to_slot": end_slot, "recovered": [], "watermark": self.watermark}
            start = self.watermark + 1
            produced = await asyncio.to_thread(self.slot_range_fetcher, start, end_slot, self.api_key)
            if not isinstance(produced, (list, tuple)):
                raise RuntimeError("slot range fetcher returned a non-list result")
            validated = []
            for candidate in produced:
                if isinstance(candidate, bool) or not isinstance(candidate, int) or candidate < start or candidate > end_slot:
                    raise RuntimeError("slot range fetcher returned out-of-range or invalid slot")
                validated.append(candidate)
            if len(validated) != len(set(validated)):
                raise RuntimeError("slot range fetcher returned duplicate slots")
            produced = sorted(validated)
            recovered = []
            for slot in produced:
                if self.processed_slots.get(slot) is True:
                    continue
                try:
                    block = await self._fetch(slot)
                except Exception:
                    self.unresolved_slots.add(slot)
                    self._save_recovery_ledger()
                    raise
                for index, transaction in enumerate(block.get("transactions") or []):
                    meta = transaction.get("meta") or {}
                    if meta.get("err") is not None:
                        continue
                    signatures = ((transaction.get("transaction") or {}).get("signatures") or [])
                    if not signatures:
                        continue
                    signature = str(signatures[0])
                    if signature in self.dispatched_signatures:
                        self._emit("canonical_signature_already_dispatched", slot=slot, signature=signature)
                        continue
                    events = events_from_transaction(transaction)
                    if not events:
                        continue
                    obs = self.observations.get(signature)
                    try:
                        self.dispatch(events, signature, slot, obs["received_at"] if obs else time.time(),
                            obs["source_endpoint"] if obs else "confirmed_block_recovery",
                            {"order_source": "helius_getBlock_confirmed_backfill", "transaction_index": index,
                             "confirmed_at_ms": int(time.time()*1000), "was_observed_processed": obs is not None})
                    except Exception as exc:
                        self.unresolved_slots.add(slot)
                        self._save_recovery_ledger()
                        self._emit("canonical_event_dispatch_failed", slot=slot, signature=signature,
                                   error_type=type(exc).__name__, error=str(exc),
                                   action="watermark_not_advanced")
                        raise
                    self.dispatched_signatures.add(signature)
                    self._save_recovery_ledger()
                self.processed_slots[slot] = True
                self.completed_slots.add(slot)
                self.unresolved_slots.discard(slot)
                self._save_recovery_ledger()
                recovered.append(slot)
                self._emit("continuity_slot_reconciled", slot=slot)
            if any(slot not in self.completed_slots for slot in produced):
                raise RuntimeError("coverage incomplete: watermark advancement blocked")
            coverage = {
                "start_slot": start, "end_slot": end_slot,
                "produced_slots": produced,
                "non_produced_slots": [slot for slot in range(start, end_slot + 1) if slot not in set(produced)],
                "completed_slots": [slot for slot in produced if slot in self.completed_slots],
                "certified_ms": int(time.time() * 1000),
            }
            self.coverage_ranges.append(coverage)
            self._save_recovery_ledger()
            self.watermark = end_slot
            self._save_watermark()
            self._emit("continuity_watermark_advanced", watermark=self.watermark, produced_slots=len(recovered))
            return {"from_slot": start, "to_slot": end_slot, "recovered": recovered, "watermark": self.watermark}

    async def _process_slot(self, slot: int):
        """Process one slot while the shared reconciliation lock is held."""
        self.in_flight_slot = slot
        try:
            try:
                block = await self._fetch(slot)
            except Exception as exc:
                self.stats["fetch_failures"] += 1
                self.stats["terminal_fetch_failures"] += 1
                self.unresolved_slots.add(slot)
                self._save_recovery_ledger()
                self._emit("confirmed_block_fetch_failed", slot=slot,
                           attempts=self.max_fetch_attempts,
                           error_type=type(exc).__name__, error=str(exc),
                           action="slot_terminally_unresolved_no_strategy_dispatch")
                return
            transactions = block.get("transactions") or []
            dispatched = 0
            for transaction_index, transaction in enumerate(transactions):
                meta = transaction.get("meta") or {}
                if meta.get("err") is not None:
                    self._emit("confirmed_failed_transaction_skipped", slot=slot, transaction_index=transaction_index)
                    continue
                signatures = ((transaction.get("transaction") or {}).get("signatures") or [])
                if not signatures:
                    self._emit("confirmed_transaction_missing_signature", slot=slot, transaction_index=transaction_index)
                    continue
                signature = str(signatures[0])
                if signature in self.dispatched_signatures:
                    self._emit("canonical_signature_already_dispatched", slot=slot, signature=signature)
                    continue
                decoded = events_from_transaction(transaction)
                if not decoded:
                    continue
                observation = self.observations.get(signature)
                received_at = observation["received_at"] if observation else time.time()
                source = observation["source_endpoint"] if observation else "confirmed_block_recovery"
                recovery = {"order_source": "helius_getBlock_confirmed", "transaction_index": transaction_index,
                            "confirmed_at_ms": int(time.time()*1000), "was_observed_processed": observation is not None}
                try:
                    self.dispatch(decoded, signature, slot, received_at, source, recovery)
                except Exception as exc:
                    self.stats["dispatch_failures"] += 1
                    self._emit("canonical_event_dispatch_failed", slot=slot, signature=signature,
                               transaction_index=transaction_index, error_type=type(exc).__name__, error=str(exc),
                               action="slot_quarantined_no_retry_to_avoid_partial_replay")
                    self.quarantined_slots.add(slot)
                    self.unresolved_slots.add(slot)
                    self._save_recovery_ledger()
                    self.processed_slots[slot] = False
                    return
                self.dispatched_signatures.add(signature)
                self._save_recovery_ledger()
                self.stats["transactions_dispatched"] += 1
                self.stats["events_dispatched"] += len(decoded)
                dispatched += 1
            self.stats["slots_recovered"] += 1
            self._emit("confirmed_slot_dispatched", slot=slot, block_transactions=len(transactions),
                       transactions_dispatched=dispatched)
            self.processed_slots[slot] = True
            self.completed_slots.add(slot)
            self.unresolved_slots.discard(slot)
            self.quarantined_slots.discard(slot)
            self._save_recovery_ledger()
        except asyncio.CancelledError:
            self.unresolved_slots.add(slot)
            self._save_recovery_ledger()
            raise
        finally:
            self.in_flight_slot = None

    async def run(self):
        """Drain queued slots; serialize worker and range reconciliation processing."""
        while True:
            slot = await self.queue.get()
            try:
                async with self.reconciliation_lock:
                    await self._process_slot(slot)
            finally:
                self.pending_slots.discard(slot)
                self.queue.task_done()

    def retry_unresolved(self, limit: int | None = None) -> list[int]:
        """Requeue persisted unresolved slots for bounded repair; caller runs worker."""
        slots = sorted(self.unresolved_slots)
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
                raise ValueError("limit must be a positive integer")
            slots = slots[:limit]
        queued = []
        for slot in slots:
            if slot in self.pending_slots:
                continue
            try:
                self.queue.put_nowait(slot)
            except asyncio.QueueFull:
                self._emit("repair_queue_full", slot=slot, action="left_unresolved")
                break
            self.pending_slots.add(slot)
            queued.append(slot)
            self._emit("unresolved_slot_requeued", slot=slot)
        return queued

    async def stop(self):
        """Report queued slots; do not silently claim they were recovered."""
        self.stopping = True
        queued = list(self.queue._queue)
        unresolved = sorted(set(queued) | self.pending_slots | self.unresolved_slots)
        if unresolved:
            self._emit("shutdown_with_unresolved_slots", slots=unresolved,
                       unresolved_count=len(unresolved))
        return {
            **self.stats,
            "pending_slots": sorted(self.pending_slots),
            "queued_slots_at_shutdown": queued,
            "unresolved_slots_at_shutdown": unresolved,
            "queue_capacity": self.queue.maxsize,
            "quarantined_slots": sorted(self.quarantined_slots),
            "persisted_signature_count": len(self.dispatched_signatures),
        }
