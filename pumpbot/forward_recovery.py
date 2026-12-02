"""Forward processed-feed to confirmed-block event recovery.

Notifications are only wake-up/observation hints. Strategy callbacks receive
canonical events decoded from confirmed blocks, never the processed log payload.
This module is paper/research infrastructure and never submits transactions.
"""
from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from typing import Callable

from .events import events_from_transaction
from .transaction_dispatch_ledger import TransactionDispatchLedger
from .slot_coverage_store import SlotCoverageStore


class ForwardSlotRecovery:
    """Bounded asynchronous slot coordinator for canonical confirmed events."""

    def __init__(
        self,
        api_key: str,
        dispatch: Callable,
        telemetry: Callable | None = None,
        *,
        fetcher: Callable | None = None,
        max_pending_slots: int = 4096,
        max_fetch_concurrency: int = 16,
        retained_signatures: int = 50_000,
        retained_slots: int = 100_000,
        max_fetch_attempts: int = 3,
        retry_base_seconds: float = 0.25,
        ledger_path: str | None = None,
        coverage_path: str | None = None,
        max_auto_reconcile_slots: int = 1000,
    ):
        if (max_pending_slots < 1 or retained_signatures < 1 or retained_slots < 1
                or max_fetch_attempts < 1 or retry_base_seconds < 0
                or isinstance(max_fetch_concurrency, bool)
                or not isinstance(max_fetch_concurrency, int) or max_fetch_concurrency < 1
                or isinstance(max_auto_reconcile_slots, bool)
                or not isinstance(max_auto_reconcile_slots, int) or max_auto_reconcile_slots < 1):
            raise ValueError("recovery bounds and retry settings must be valid")
        if fetcher is None:
            from .slot_order import fetch_confirmed_block
            fetcher = fetch_confirmed_block
        self.api_key = api_key
        self.dispatch = dispatch
        self.telemetry = telemetry
        self.fetcher = fetcher
        self.queue: asyncio.Queue[int] = asyncio.Queue(maxsize=max_pending_slots)
        self.max_fetch_concurrency = max_fetch_concurrency
        # Fetch ahead concurrently, but keep canonical block dispatch serial and ordered.
        self.fetch_tasks: dict[int, asyncio.Task] = {}
        self.last_recovered_slot: int | None = None
        self.pending_slots: set[int] = set()
        self.unresolved_slots: set[int] = set()
        self.in_flight_slot: int | None = None
        self.observations: OrderedDict[str, dict] = OrderedDict()
        self.processed_slots: OrderedDict[int, bool] = OrderedDict()
        self.retained_signatures = retained_signatures
        self.retained_slots = retained_slots
        self.max_fetch_attempts = max_fetch_attempts
        self.retry_base_seconds = retry_base_seconds
        self.dispatch_ledger = TransactionDispatchLedger(ledger_path) if ledger_path else None
        self.coverage = SlotCoverageStore(coverage_path) if coverage_path else None
        if self.coverage and self.coverage.watermark is not None:
            self.last_recovered_slot = self.coverage.watermark
        self.overflow_backlog: set[int] = set()
        if self.coverage:
            for recovered_slot in self.coverage.unresolved():
                if self.coverage.slots.get(recovered_slot) == "unresolved":
                    self.overflow_backlog.add(recovered_slot)
        self.session_claimed_signatures: set[str] = set()
        self.stats = {
            "notifications": 0, "slots_queued": 0, "slots_recovered": 0,
            "transactions_dispatched": 0, "events_dispatched": 0,
            "fetch_failures": 0, "fetch_retry_attempts": 0,
            "terminal_fetch_failures": 0, "dispatch_failures": 0, "missing_slot": 0,
            "failed_transactions_skipped": 0,
            "queue_overflow": 0, "late_notifications": 0,
            "prefetch_started": 0, "prefetch_reused": 0,
            "ledger_duplicates": 0, "ledger_quarantines": 0, "ledger_conflicts": 0,
        }
        self.stopping = False
        self.worker_task: asyncio.Task | None = None
        self.highest_notified_slot: int | None = None
        # Ordinary gaps between Pump-program notifications are expected: the
        # subscription does not report unrelated Solana slots. Only reconcile
        # a range after an actual websocket reconnect.
        self._reconnect_gap_starts: dict[str, int] = {}
        self._auto_reconcile_tasks: set[asyncio.Task] = set()
        self._auto_reconcile_ranges: set[tuple[int, int]] = set()
        self.max_auto_reconcile_slots = max_auto_reconcile_slots
        persisted_failed_ranges = set(self.coverage.failed_ranges if self.coverage else ())
        # Large historical gaps remain visible to the quality gate, but must not
        # become a chronological barrier that starves newly arriving live slots.
        self.nonblocking_gap_ranges: set[tuple[int, int]] = {
            item for item in persisted_failed_ranges
            if item[1] - item[0] + 1 > self.max_auto_reconcile_slots
        }
        self._failed_auto_reconcile_ranges: set[tuple[int, int]] = (
            persisted_failed_ranges - self.nonblocking_gap_ranges
        )
        self.auto_reconcile_max_range = 1000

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
        previous_high = self.highest_notified_slot
        self.highest_notified_slot = max(slot, previous_high or slot)
        # logsSubscribe(mentions=Pump program) is sparse by design. A normal
        # slot jump means only that no Pump notification was emitted for the
        # intervening slots; scanning every one with getBlocks/getBlock creates
        # thousands of irrelevant RPC calls and blocks the live strategy queue.
        # Backfill is reserved for a measured websocket reconnect gap.
        for endpoint, gap_start_slot in list(self._reconnect_gap_starts.items()):
            if slot <= gap_start_slot:
                continue
            if slot > gap_start_slot + 1:
                gap_start, gap_end = gap_start_slot + 1, slot - 1
                gap_size = gap_end - gap_start + 1
                if gap_size > self.max_auto_reconcile_slots:
                    gap = (gap_start, gap_end)
                    self.nonblocking_gap_ranges.add(gap)
                    if self.coverage:
                        self.coverage.add_failed_range(*gap)
                    self._emit(
                        "websocket_reconnect_gap_deferred", endpoint=endpoint,
                        start_slot=gap_start, end_slot=gap_end, gap_slots=gap_size,
                        max_auto_reconcile_slots=self.max_auto_reconcile_slots,
                        observed_resume_slot=slot,
                        action="record_incomplete_gap_without_blocking_live_dispatch",
                    )
                else:
                    while gap_start <= gap_end:
                        chunk_end = min(gap_end, gap_start + self.auto_reconcile_max_range - 1)
                        self._schedule_auto_reconcile(gap_start, chunk_end)
                        gap_start = chunk_end + 1
                    self._emit("websocket_reconnect_gap_scheduled", endpoint=endpoint,
                               start_slot=gap_start_slot + 1, end_slot=slot - 1,
                               observed_resume_slot=slot)
            else:
                self._emit("websocket_reconnect_without_missing_slots", endpoint=endpoint,
                           last_observed_slot=gap_start_slot, resumed_slot=slot)
            self._reconnect_gap_starts.pop(endpoint, None)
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
        covered_state = self.coverage.slots.get(slot) if self.coverage else None
        if covered_state in ("complete", "quarantined"):
            self.stats["late_notifications"] += 1
            self._emit("notification_for_persistently_covered_slot",
                       slot=slot, signature=str(signature), coverage_state=covered_state)
            return
        if slot in self.pending_slots:
            return
        try:
            self.queue.put_nowait(slot)
        except asyncio.QueueFull:
            self.stats["queue_overflow"] += 1
            self.overflow_backlog.add(slot)
            if self.coverage:
                self.coverage.record(slot, "unresolved")
            self._emit("slot_queue_overflow", slot=slot, signature=str(signature),
                       action="deferred_for_reconciliation")
            return
        self.pending_slots.add(slot)
        self.stats["slots_queued"] += 1
        self._emit("slot_queued", slot=slot)

    def note_feed_reconnect(self, endpoint: str, last_observed_slot: int | None):
        """Record a real websocket outage so only that interval is backfilled."""
        if isinstance(last_observed_slot, bool) or not isinstance(last_observed_slot, int) or last_observed_slot <= 0:
            self._emit("websocket_reconnect_without_slot_anchor", endpoint=str(endpoint))
            return
        self._reconnect_gap_starts[str(endpoint)] = max(
            last_observed_slot, self._reconnect_gap_starts.get(str(endpoint), 0)
        )
        self._emit("websocket_reconnect_anchor", endpoint=str(endpoint),
                   last_observed_slot=last_observed_slot)

    def _refill_queue_from_backlog(self):
        """Move the oldest deferred slots back into the bounded worker queue."""
        while self.overflow_backlog and not self.queue.full():
            next_slot = min(self.overflow_backlog)
            # Keep a failed gap barrier fail-closed; later slots must remain deferred.
            if any(start <= next_slot for start, _ in self._failed_auto_reconcile_ranges):
                break
            self.overflow_backlog.discard(next_slot)
            if next_slot in self.pending_slots or next_slot in self.processed_slots:
                continue
            try:
                self.queue.put_nowait(next_slot)
            except asyncio.QueueFull:
                self.overflow_backlog.add(next_slot)
                break
            self.pending_slots.add(next_slot)
            self._emit("overflow_slot_requeued", slot=next_slot)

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

    async def run(self):
        """Drain queued slots until cancelled; RPC work never blocks feed intake."""
        self.worker_task = asyncio.current_task()
        # Seed persisted unresolved slots before waiting for fresh notifications.
        while self.overflow_backlog and not self.queue.full():
            seed = min(self.overflow_backlog)
            self.overflow_backlog.discard(seed)
            try:
                self.queue.put_nowait(seed)
                self.pending_slots.add(seed)
            except asyncio.QueueFull:
                self.overflow_backlog.add(seed)
                break
        while True:
            slot = await self.queue.get()
            self.in_flight_slot = slot
            # Chronological recovery gate: settle gap discovery before dispatching
            # the later slot that triggered it, and defer while earlier slots wait.
            pending_discovery = list(self._auto_reconcile_tasks)
            if pending_discovery:
                await asyncio.gather(*pending_discovery, return_exceptions=True)
            blocking_ranges = [
                (start, end) for start, end in self._failed_auto_reconcile_ranges
                if start <= slot
            ]
            queued_earlier = [
                queued_slot for queued_slot in list(self.queue._queue)
                if queued_slot < slot
            ]
            backlog_earlier = [queued_slot for queued_slot in self.overflow_backlog if queued_slot < slot]
            if blocking_ranges or queued_earlier or backlog_earlier:
                if blocking_ranges:
                    self._emit("slot_dispatch_blocked_by_failed_gap_discovery",
                               slot=slot, ranges=blocking_ranges,
                               action="fail_closed_deferred")
                else:
                    self._emit("slot_dispatch_deferred_for_chronological_recovery",
                               slot=slot, earlier_queued_slots=sorted(set(queued_earlier + backlog_earlier)))
                self.overflow_backlog.add(slot)
                if blocking_ranges and self.coverage:
                    self.coverage.record(slot, "unresolved")
                self.pending_slots.discard(slot)
                self.in_flight_slot = None
                self.queue.task_done()
                # This path is outside the fetch try/finally below. Refill here
                # or a fully deferred queue can empty and leave the worker asleep
                # forever with thousands of slots stranded in overflow_backlog.
                self._refill_queue_from_backlog()
                continue
            try:
                # Prefetch upcoming queued blocks in parallel. Strategy callbacks
                # still execute strictly in slot order below.
                current_task = self.fetch_tasks.get(slot)
                if current_task is None:
                    current_task = asyncio.create_task(self._fetch(slot))
                    self.fetch_tasks[slot] = current_task
                else:
                    self.stats["prefetch_reused"] += 1
                for candidate in sorted(set(self.queue._queue)):
                    if len(self.fetch_tasks) >= self.max_fetch_concurrency:
                        break
                    if candidate <= slot or candidate in self.fetch_tasks:
                        continue
                    # Never fetch beyond an unresolved chronological barrier.
                    if any(start <= candidate for start, _end in self._failed_auto_reconcile_ranges):
                        break
                    if any(earlier < candidate for earlier in self.overflow_backlog):
                        break
                    if any(earlier < candidate for earlier in self.unresolved_slots):
                        break
                    self.fetch_tasks[candidate] = asyncio.create_task(self._fetch(candidate))
                    self.stats["prefetch_started"] += 1
                try:
                    block = await current_task
                except Exception as exc:
                    self.fetch_tasks.pop(slot, None)
                    self.stats["fetch_failures"] += 1
                    self.stats["terminal_fetch_failures"] += 1
                    self.unresolved_slots.add(slot)
                    if self.coverage:
                        self.coverage.record(slot, "unresolved")
                    self._emit("confirmed_block_fetch_failed", slot=slot,
                               attempts=self.max_fetch_attempts,
                               error_type=type(exc).__name__, error=str(exc),
                               action="slot_terminally_unresolved_no_strategy_dispatch")
                    continue

                # A lower slot or a newly discovered gap may arrive while this
                # block is being fetched. Retain the fetched block, but do not
                # dispatch it ahead of that earlier canonical history.
                pending_discovery = list(self._auto_reconcile_tasks)
                if pending_discovery:
                    await asyncio.gather(*pending_discovery, return_exceptions=True)
                blocking_ranges = [
                    (start, end) for start, end in self._failed_auto_reconcile_ranges
                    if start <= slot
                ]
                queued_earlier = [queued_slot for queued_slot in list(self.queue._queue) if queued_slot < slot]
                backlog_earlier = [queued_slot for queued_slot in self.overflow_backlog if queued_slot < slot]
                if blocking_ranges or queued_earlier or backlog_earlier:
                    self.overflow_backlog.add(slot)
                    if self.coverage:
                        self.coverage.record(slot, "unresolved")
                    self._emit("slot_dispatch_deferred_after_prefetch", slot=slot,
                               earlier_queued_slots=sorted(set(queued_earlier + backlog_earlier)),
                               blocking_ranges=blocking_ranges,
                               action="retain_fetched_block_until_earlier_history_is_dispatched")
                    continue
                self.fetch_tasks.pop(slot, None)

                transactions = block.get("transactions") or []
                dispatched = 0
                failed_transactions_skipped = 0
                for transaction_index, transaction in enumerate(transactions):
                    meta = transaction.get("meta") or {}
                    if meta.get("err") is not None:
                        failed_transactions_skipped += 1
                        continue
                    tx = transaction.get("transaction") or {}
                    signatures = tx.get("signatures") or []
                    if not signatures:
                        self._emit("confirmed_transaction_missing_signature",
                                   slot=slot, transaction_index=transaction_index)
                        continue
                    signature = str(signatures[0])
                    decoded = events_from_transaction(transaction)
                    if not decoded:
                        continue
                    observation = self.observations.get(signature)
                    received_at = (
                        observation["received_at"] if observation
                        else time.time()
                    )
                    source = (
                        observation["source_endpoint"] if observation
                        else "confirmed_block_recovery"
                    )
                    recovery = {
                        "order_source": "helius_getBlock_confirmed",
                        "transaction_index": transaction_index,
                        "confirmed_at_ms": int(time.time() * 1000),
                        "was_observed_processed": observation is not None,
                    }
                    ledger_payload = [{"kind": kind, "event": event} for kind, event in decoded]
                    if self.dispatch_ledger is not None:
                        if signature in self.session_claimed_signatures:
                            self.stats["ledger_duplicates"] += 1
                            self._emit("dispatch_ledger_duplicate_in_session", slot=slot, signature=signature,
                                       action="slot_quarantined")
                            self.stats["ledger_quarantines"] += 1
                            dispatched = -1
                            break
                        claim = self.dispatch_ledger.claim(signature, ledger_payload)
                        if claim != "claimed":
                            self.stats["ledger_duplicates"] += 1
                            self._emit("dispatch_ledger_blocked", slot=slot, signature=signature, state=claim, action="not_dispatched")
                            if claim == "completed":
                                continue
                            self.stats["ledger_quarantines"] += 1
                            if claim == "conflict": self.stats["ledger_conflicts"] += 1
                            dispatched = -1
                            break
                        self.session_claimed_signatures.add(signature)
                    try:
                        self.dispatch(decoded, signature, slot, received_at, source, recovery)
                        if self.dispatch_ledger is not None:
                            self.dispatch_ledger.complete(signature, ledger_payload)
                    except Exception as exc:
                        self.stats["dispatch_failures"] += 1
                        self._emit("canonical_event_dispatch_failed", slot=slot,
                                   signature=signature, transaction_index=transaction_index,
                                   error_type=type(exc).__name__, error=str(exc),
                                   action="slot_quarantined_no_retry_to_avoid_partial_replay")
                        dispatched = -1
                        break
                    self.stats["transactions_dispatched"] += 1
                    self.stats["events_dispatched"] += len(decoded)
                    dispatched += 1

                if failed_transactions_skipped:
                    self.stats["failed_transactions_skipped"] += failed_transactions_skipped
                    self._emit(
                        "confirmed_failed_transactions_skipped",
                        slot=slot,
                        count=failed_transactions_skipped,
                    )

                if dispatched < 0:
                    self.processed_slots[slot] = False  # partial application is ambiguous; quarantine
                    if self.coverage:
                        self.coverage.record(slot, "quarantined")
                    self.processed_slots.move_to_end(slot)
                    while len(self.processed_slots) > self.retained_slots:
                        self.processed_slots.popitem(last=False)
                    continue
                self.stats["slots_recovered"] += 1
                self.last_recovered_slot = max(slot, self.last_recovered_slot or slot)
                if self.coverage:
                    self.coverage.record(slot, "complete")
                self.unresolved_slots.discard(slot)
                self._emit("confirmed_slot_dispatched", slot=slot,
                           block_transactions=len(transactions),
                           transactions_dispatched=dispatched)
                self.processed_slots[slot] = True
                self.processed_slots.move_to_end(slot)
                while len(self.processed_slots) > self.retained_slots:
                    self.processed_slots.popitem(last=False)
            except asyncio.CancelledError:
                self.unresolved_slots.add(slot)
                raise
            finally:
                self.pending_slots.discard(slot)
                self.in_flight_slot = None
                self.queue.task_done()
                self._refill_queue_from_backlog()

    async def stop(self, *, drain_timeout_seconds: float = 120.0):
        """Stop intake and drain queued/deferred confirmed slots before shutdown.

        The worker remains active while the queue and overflow backlog are drained.
        A bounded timeout preserves the remaining slots as explicitly unresolved.
        """
        if drain_timeout_seconds < 0:
            raise ValueError("drain timeout cannot be negative")
        self.stopping = True
        shutdown_started = time.monotonic()
        discovery_tasks = list(self._auto_reconcile_tasks)
        if discovery_tasks:
            # Reconnect-range discovery is part of shutdown, but it must never
            # hold shutdown hostage ahead of the bounded slot-drain deadline.
            # Reserve most of the budget for canonical queued-slot recovery.
            discovery_timeout = min(60.0, drain_timeout_seconds * 0.1)
            if discovery_timeout > 0:
                _done, pending_discovery = await asyncio.wait(
                    discovery_tasks, timeout=discovery_timeout
                )
            else:
                pending_discovery = set(discovery_tasks)
            if pending_discovery:
                pending_ranges = sorted(self._auto_reconcile_ranges)
                for start_slot, end_slot in pending_ranges:
                    self._failed_auto_reconcile_ranges.add((start_slot, end_slot))
                    if self.coverage:
                        self.coverage.add_failed_range(start_slot, end_slot)
                self._emit(
                    "shutdown_reconciliation_timeout",
                    timeout_seconds=round(discovery_timeout, 3),
                    pending_ranges=pending_ranges,
                    action="ranges_marked_unresolved_shutdown_continues",
                )
                for task in pending_discovery:
                    task.cancel()
                await asyncio.gather(*pending_discovery, return_exceptions=True)
            completed_discovery = [task for task in discovery_tasks if task.done()]
            if completed_discovery:
                await asyncio.gather(*completed_discovery, return_exceptions=True)

        worker = self.worker_task
        drain_timed_out = False
        if worker is not None and not worker.done() and drain_timeout_seconds > 0:
            async def drain_all():
                while True:
                    await self.queue.join()
                    if not self.overflow_backlog:
                        return
                    next_slot = min(self.overflow_backlog)
                    blocked = any(start <= next_slot for start, _ in self._failed_auto_reconcile_ranges)
                    if blocked:
                        return
                    self.overflow_backlog.discard(next_slot)
                    if next_slot in self.processed_slots or next_slot in self.pending_slots:
                        continue
                    try:
                        self.queue.put_nowait(next_slot)
                        self.pending_slots.add(next_slot)
                    except asyncio.QueueFull:
                        self.overflow_backlog.add(next_slot)
                        await asyncio.sleep(0)

            try:
                remaining_drain_seconds = max(
                    0.0, drain_timeout_seconds - (time.monotonic() - shutdown_started)
                )
                if remaining_drain_seconds <= 0:
                    raise asyncio.TimeoutError
                await asyncio.wait_for(drain_all(), timeout=remaining_drain_seconds)
            except asyncio.TimeoutError:
                drain_timed_out = True
                self._emit(
                    "shutdown_drain_timeout",
                    timeout_seconds=drain_timeout_seconds,
                    queued_slots=self.queue.qsize(),
                    overflow_backlog=len(self.overflow_backlog),
                    action="remaining_slots_reported_unresolved",
                )

        if drain_timed_out:
            outstanding_fetches = list(self.fetch_tasks.values())
            for task in outstanding_fetches:
                task.cancel()
            if outstanding_fetches:
                await asyncio.gather(*outstanding_fetches, return_exceptions=True)
            self.fetch_tasks.clear()

        queued = list(self.queue._queue)
        unresolved_set = set(queued) | self.pending_slots | self.unresolved_slots | self.overflow_backlog
        if self.in_flight_slot is not None:
            unresolved_set.add(self.in_flight_slot)
        unresolved = sorted(unresolved_set)
        if unresolved:
            self._emit("shutdown_with_unresolved_slots", slots=unresolved,
                       unresolved_count=len(unresolved), drain_timed_out=drain_timed_out)
        return self.shutdown_report(drain_timed_out=drain_timed_out)

    def shutdown_report(self, *, drain_timed_out: bool, interrupted: bool = False,
                        shutdown_error: str | None = None) -> dict:
        """Build durable best-effort shutdown evidence, including outstanding work."""
        queued = list(self.queue._queue)
        unresolved = sorted(set(queued) | self.pending_slots | self.unresolved_slots | self.overflow_backlog
                            | ({self.in_flight_slot} if self.in_flight_slot is not None else set()))
        report = {
            **self.stats,
            "pending_slots": sorted(self.pending_slots),
            "queued_slots_at_shutdown": queued,
            "unresolved_slots_at_shutdown": unresolved,
            "queue_capacity": self.queue.maxsize,
            "max_fetch_concurrency": self.max_fetch_concurrency,
            "prefetch_tasks_at_shutdown": len(self.fetch_tasks),
            "highest_notified_slot": self.highest_notified_slot,
            "last_recovered_slot": self.last_recovered_slot,
            "coverage": self.coverage.snapshot() if self.coverage else None,
            "overflow_backlog": sorted(self.overflow_backlog),
            "automatic_reconciliation_pending": sorted(self._auto_reconcile_ranges),
            "failed_reconciliation_ranges": sorted(self._failed_auto_reconcile_ranges),
            "nonblocking_gap_ranges": [list(item) for item in sorted(self.nonblocking_gap_ranges)],
            "max_auto_reconcile_slots": self.max_auto_reconcile_slots,
            "drain_timed_out": bool(drain_timed_out),
            "shutdown_interrupted": bool(interrupted),
        }
        if shutdown_error:
            report["shutdown_error"] = shutdown_error
        return report

    def _schedule_auto_reconcile(self, start_slot: int, end_slot: int):
        key = (start_slot, end_slot)
        if key in self._auto_reconcile_ranges:
            return
        self._auto_reconcile_ranges.add(key)
        task = asyncio.create_task(self._auto_reconcile(start_slot, end_slot))
        self._auto_reconcile_tasks.add(task)
        task.add_done_callback(self._auto_reconcile_tasks.discard)

    async def _auto_reconcile(self, start_slot: int, end_slot: int):
        try:
            result = await self.reconcile_range(start_slot, end_slot, max_range=self.auto_reconcile_max_range)
            self._emit("automatic_slot_gap_reconciliation", **result)
        except Exception as exc:
            # Keep the barrier until successful retry; fail closed.
            self._failed_auto_reconcile_ranges.add((start_slot, end_slot))
            if self.coverage:
                self.coverage.add_failed_range(start_slot, end_slot)
            self._emit("automatic_slot_gap_reconciliation_failed", start_slot=start_slot,
                       end_slot=end_slot, error_type=type(exc).__name__, error=str(exc),
                       action="range_barrier_retained_fail_closed")
        finally:
            self._auto_reconcile_ranges.discard((start_slot, end_slot))

    async def reconcile_range(self, start_slot: int, end_slot: int, *, max_range: int = 1000):
        """Discover produced slots in a bounded confirmed RPC range and queue them.

        This is an explicit range-reconciliation primitive. Callers must supply a
        trusted range boundary; it does not infer chain completeness or move a
        coverage watermark. Discovered slots are queued/deferred for canonical
        block processing, with duplicate suppression and capacity bounds.
        """
        if (isinstance(start_slot, bool) or isinstance(end_slot, bool)
                or not isinstance(start_slot, int) or not isinstance(end_slot, int)
                or start_slot <= 0 or end_slot < start_slot):
            raise ValueError("invalid reconciliation range")
        if max_range < 1 or end_slot - start_slot + 1 > max_range:
            raise ValueError("reconciliation range exceeds configured bound")
        from .slot_order import fetch_confirmed_slots
        slots = await asyncio.to_thread(
            fetch_confirmed_slots, start_slot, end_slot, self.api_key
        )
        self._failed_auto_reconcile_ranges.discard((start_slot, end_slot))
        if self.coverage:
            self.coverage.clear_failed_range(start_slot, end_slot)
        queued, deferred, skipped = 0, 0, 0
        for slot in slots:
            if slot in self.processed_slots or slot in self.pending_slots or slot in self.overflow_backlog:
                skipped += 1
                continue
            try:
                self.queue.put_nowait(slot)
                self.pending_slots.add(slot)
                queued += 1
            except asyncio.QueueFull:
                self.overflow_backlog.add(slot)
                if self.coverage and self.coverage.slots.get(slot) != "complete":
                    self.coverage.record(slot, "unresolved")
                deferred += 1
        self._emit("confirmed_slot_range_reconciled", start_slot=start_slot,
                   end_slot=end_slot, produced_slots=len(slots), queued=queued,
                   deferred=deferred, skipped=skipped,
                   caveat="range discovery does not establish full coverage")
        return {"start_slot": start_slot, "end_slot": end_slot,
                "produced_slots": slots, "queued": queued,
                "deferred": deferred, "skipped": skipped}
