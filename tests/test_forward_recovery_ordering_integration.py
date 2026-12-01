import asyncio

from pumpbot.forward_recovery import ForwardSlotRecovery


def test_gap_discovery_dispatches_discovered_slots_before_triggering_slot(monkeypatch):
    import pumpbot.slot_order as slot_order

    async def scenario():
        fetched = []
        telemetry = []

        def block_fetch(slot, api_key, delay_seconds=0):
            fetched.append(slot)
            return {"transactions": []}

        def slots_fetch(start, end, api_key):
            assert (start, end) == (11, 12)
            return [11, 12]

        monkeypatch.setattr(slot_order, "fetch_confirmed_slots", slots_fetch)
        recovery = ForwardSlotRecovery("test", lambda *args: None, fetcher=block_fetch,
                                      telemetry=telemetry.append,
                                      max_pending_slots=16, max_fetch_concurrency=4,
                                      retry_base_seconds=0)
        worker = asyncio.create_task(recovery.run())
        recovery.enqueue([], "sig-10", 10, 1.0, "provider")
        recovery.note_feed_reconnect("provider", 10)
        recovery.enqueue([], "sig-13", 13, 2.0, "provider")
        try:
            for _ in range(300):
                if recovery.stats["slots_recovered"] >= 4:
                    break
                await asyncio.sleep(0.01)
            assert sorted(fetched) == [10, 11, 12, 13]
            completed = [item["slot"] for item in telemetry if item["status"] == "confirmed_slot_dispatched"]
            assert completed == [10, 11, 12, 13]
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    asyncio.run(scenario())


def test_failed_gap_discovery_fails_closed(monkeypatch):
    import pumpbot.slot_order as slot_order

    async def scenario():
        fetched = []

        def block_fetch(slot, api_key, delay_seconds=0):
            fetched.append(slot)
            return {"transactions": []}

        def slots_fetch(start, end, api_key):
            raise RuntimeError("provider unavailable")

        monkeypatch.setattr(slot_order, "fetch_confirmed_slots", slots_fetch)
        recovery = ForwardSlotRecovery("test", lambda *args: None, fetcher=block_fetch,
                                      max_pending_slots=16, retry_base_seconds=0)
        worker = asyncio.create_task(recovery.run())
        recovery.enqueue([], "sig-10", 10, 1.0, "provider")
        recovery.note_feed_reconnect("provider", 10)
        recovery.enqueue([], "sig-13", 13, 2.0, "provider")
        try:
            for _ in range(100):
                if recovery._failed_auto_reconcile_ranges:
                    break
                await asyncio.sleep(0.01)
            assert (11, 12) in recovery._failed_auto_reconcile_ranges
            assert 13 not in fetched
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    asyncio.run(scenario())



def test_failed_gap_barrier_survives_restart_and_blocks_backlog(tmp_path, monkeypatch):
    import pumpbot.slot_order as slot_order

    async def scenario():
        coverage_path = str(tmp_path / "coverage.json")

        def block_fetch(slot, api_key, delay_seconds=0):
            return {"transactions": []}

        def slots_fetch(start, end, api_key):
            raise RuntimeError("provider unavailable")

        monkeypatch.setattr(slot_order, "fetch_confirmed_slots", slots_fetch)
        first = ForwardSlotRecovery("test", lambda *args: None, fetcher=block_fetch,
                                   coverage_path=coverage_path, max_pending_slots=16,
                                   retry_base_seconds=0)
        worker = asyncio.create_task(first.run())
        first.enqueue([], "sig-10", 10, 1.0, "provider")
        first.note_feed_reconnect("provider", 10)
        first.enqueue([], "sig-13", 13, 2.0, "provider")
        try:
            for _ in range(100):
                if (11, 12) in first._failed_auto_reconcile_ranges:
                    break
                await asyncio.sleep(0.01)
            assert (11, 12) in first._failed_auto_reconcile_ranges
            # Wait until the triggering slot is actually deferred and persisted.
            # Range-discovery failure and worker deferral are asynchronous stages.
            for _ in range(100):
                if first.coverage and first.coverage.slots.get(13) == "unresolved":
                    break
                await asyncio.sleep(0.01)
            assert 13 in first.overflow_backlog or 13 in first.pending_slots
            assert first.coverage.slots.get(13) == "unresolved"
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

        restarted = ForwardSlotRecovery("test", lambda *args: None, fetcher=block_fetch,
                                       coverage_path=coverage_path, max_pending_slots=16,
                                       retry_base_seconds=0)
        assert (11, 12) in restarted._failed_auto_reconcile_ranges
        assert (11, 12) in restarted.coverage.failed_ranges
        assert 13 in restarted.overflow_backlog
        # Barrier must not be silently reset by constructing a fresh coordinator.

    asyncio.run(scenario())


def test_partial_callback_failure_quarantines_slot_and_stale_claim(tmp_path, monkeypatch):
    import pumpbot.forward_recovery as forward_recovery

    async def scenario():
        ledger_path = str(tmp_path / "ledger.json")
        coverage_path = str(tmp_path / "coverage.json")
        transaction = {"transaction": {"signatures": ["partial-signature"]},
                       "meta": {"err": None}}
        block = {"transactions": [transaction]}
        monkeypatch.setattr(forward_recovery, "events_from_transaction",
                            lambda tx: [("trade", {"mint": "mint-a"})])

        def fail_dispatch(*args):
            raise RuntimeError("simulated partial callback failure")

        recovery = ForwardSlotRecovery("test", fail_dispatch,
                                      fetcher=lambda *args, **kwargs: block,
                                      ledger_path=ledger_path, coverage_path=coverage_path,
                                      retry_base_seconds=0)
        worker = asyncio.create_task(recovery.run())
        recovery.enqueue([], "feed-signature", 20, 1.0)
        try:
            for _ in range(100):
                if recovery.coverage.slots.get(20) == "quarantined":
                    break
                await asyncio.sleep(0.01)
            assert recovery.coverage.slots[20] == "quarantined"
            assert recovery.dispatch_ledger.records["partial-signature"]["state"] == "claimed"
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

        # Reopening the ledger converts a crash/ambiguous claim into quarantine.
        from pumpbot.transaction_dispatch_ledger import TransactionDispatchLedger
        reopened = TransactionDispatchLedger(ledger_path)
        assert reopened.records["partial-signature"]["state"] == "quarantined"

    asyncio.run(scenario())
