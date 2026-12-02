import asyncio

from pumpbot import forward_recovery


def test_stop_bounds_pending_automatic_reconciliation_and_preserves_barrier():
    telemetry = []

    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key",
            lambda *args: None,
            telemetry=telemetry.append,
            fetcher=lambda *args, **kwargs: {"transactions": []},
        )
        gap = (100, 102)
        coordinator._auto_reconcile_ranges.add(gap)

        async def never_finishes():
            try:
                await asyncio.Event().wait()
            finally:
                coordinator._auto_reconcile_ranges.discard(gap)

        task = asyncio.create_task(never_finishes())
        coordinator._auto_reconcile_tasks.add(task)
        report = await asyncio.wait_for(
            coordinator.stop(drain_timeout_seconds=0.1),
            timeout=0.5,
        )

        assert task.cancelled()
        assert report["failed_reconciliation_ranges"] == [gap]
        assert any(
            item["status"] == "shutdown_reconciliation_timeout"
            for item in telemetry
        )

    asyncio.run(scenario())


def test_failed_transactions_emit_one_aggregate_telemetry_record(monkeypatch):
    telemetry = []
    dispatched = []
    failed_count = 80

    monkeypatch.setattr(
        forward_recovery,
        "events_from_transaction",
        lambda tx: [("create", {"mint": "ok"})],
    )

    def transaction(signature, failed=False):
        return {
            "meta": {"err": {"InstructionError": [0, "Custom"]} if failed else None},
            "transaction": {"signatures": [signature]},
        }

    async def scenario():
        block = {
            "transactions": [
                transaction(f"failed-{index}", failed=True)
                for index in range(failed_count)
            ] + [transaction("successful")],
        }
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key",
            lambda *args: dispatched.append(args[1]),
            telemetry=telemetry.append,
            fetcher=lambda *args, **kwargs: block,
        )
        coordinator.enqueue([], "notification", 500, 1.0)
        worker = asyncio.create_task(coordinator.run())
        try:
            await asyncio.wait_for(coordinator.queue.join(), timeout=2)
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        report = await coordinator.stop()

        assert report["failed_transactions_skipped"] == failed_count
        assert report["slots_recovered"] == 1

    asyncio.run(scenario())

    aggregate = [
        item for item in telemetry
        if item["status"] == "confirmed_failed_transactions_skipped"
    ]
    assert len(aggregate) == 1
    assert aggregate[0]["count"] == failed_count
    assert dispatched == ["successful"]
    assert not any(
        item["status"] == "confirmed_failed_transaction_skipped"
        for item in telemetry
    )
