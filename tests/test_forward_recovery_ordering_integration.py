import asyncio

from pumpbot.forward_recovery import ForwardSlotRecovery


def test_gap_discovery_dispatches_discovered_slots_before_triggering_slot(monkeypatch):
    import pumpbot.slot_order as slot_order

    async def scenario():
        fetched = []

        def block_fetch(slot, api_key, delay_seconds=0):
            fetched.append(slot)
            return {"transactions": []}

        def slots_fetch(start, end, api_key):
            assert (start, end) == (11, 12)
            return [11, 12]

        monkeypatch.setattr(slot_order, "fetch_confirmed_slots", slots_fetch)
        recovery = ForwardSlotRecovery("test", lambda *args: None, fetcher=block_fetch,
                                      max_pending_slots=16, retry_base_seconds=0)
        worker = asyncio.create_task(recovery.run())
        recovery.enqueue([], "sig-10", 10, 1.0)
        recovery.enqueue([], "sig-13", 13, 2.0)
        try:
            for _ in range(100):
                if len(fetched) >= 4:
                    break
                await asyncio.sleep(0.01)
            assert fetched == [10, 11, 12, 13]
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
        recovery.enqueue([], "sig-10", 10, 1.0)
        recovery.enqueue([], "sig-13", 13, 2.0)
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
