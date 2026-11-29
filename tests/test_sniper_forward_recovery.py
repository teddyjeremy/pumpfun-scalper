import asyncio

from pumpbot import forward_recovery


def _transaction(signature):
    return {
        "transaction": {"signatures": [signature]},
        "meta": {"logMessages": None, "innerInstructions": [{"index": 0, "instructions": []}]},
    }


def test_confirmed_slot_dispatches_cpi_only_transactions_in_block_order(monkeypatch):
    decoded = {
        "mint": "mint",
        "timestamp": 100,
        "virtual_sol_reserves": 10,
        "virtual_token_reserves": 20,
    }
    monkeypatch.setattr(
        forward_recovery, "events_from_transaction",
        lambda tx: [("create", {**decoded, "mint": tx["transaction"]["signatures"][0]})],
    )
    seen = []
    block = {"transactions": [_transaction("sig-b"), _transaction("sig-a")]}

    def fetcher(slot, api_key, delay_seconds=0):
        assert slot == 77
        assert api_key == "test-key"
        return block

    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: seen.append(args), fetcher=fetcher,
        )
        coordinator.enqueue([], "sig-a", 77, 10.0, "provider-a")
        coordinator.enqueue([], "sig-b", 77, 9.0, "provider-b")
        assert coordinator.queue.qsize() == 1
        worker = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(coordinator.queue.join(), timeout=2)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        report = await coordinator.stop()
        assert report["slots_recovered"] == 1
        assert report["events_dispatched"] == 2

    asyncio.run(scenario())
    assert [args[1] for args in seen] == ["sig-b", "sig-a"]
    assert seen[0][4] == "provider-b"
    assert seen[0][5]["transaction_index"] == 0
    assert seen[1][5]["transaction_index"] == 1
    assert seen[1][5]["order_source"] == "helius_getBlock_confirmed"


def test_failed_confirmed_slot_is_quarantined_and_worker_survives(monkeypatch):
    monkeypatch.setattr(forward_recovery, "events_from_transaction", lambda tx: [("create", {"mint": "mint"})])
    telemetry = []
    seen = []

    def fetcher(slot, api_key, delay_seconds=0):
        if slot == 10:
            raise RuntimeError("not confirmed")
        return {"transactions": [_transaction("sig-ok")]}

    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: seen.append(args),
            telemetry=telemetry.append, fetcher=fetcher,
            max_fetch_attempts=2, retry_base_seconds=0,
        )
        coordinator.enqueue([], "sig-fail", 10, 1.0)
        coordinator.enqueue([], "sig-ok", 11, 2.0)
        worker = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(coordinator.queue.join(), timeout=2)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        report = await coordinator.stop()
        assert report["fetch_failures"] == 1
        assert report["fetch_retry_attempts"] == 1
        assert report["terminal_fetch_failures"] == 1
        assert report["slots_recovered"] == 1

    asyncio.run(scenario())
    assert [item[1] for item in seen] == ["sig-ok"]
    assert any(item["status"] == "confirmed_block_fetch_retry" for item in telemetry)
    assert any(item["status"] == "confirmed_block_fetch_failed" for item in telemetry)



def test_confirmed_slot_fetch_retries_and_recovers_on_transient_error(monkeypatch):
    monkeypatch.setattr(forward_recovery, "events_from_transaction", lambda tx: [("create", {"mint": "mint"})])
    seen = []
    telemetry = []
    attempts = 0

    def fetcher(slot, api_key, delay_seconds=0):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("temporary RPC failure")
        return {"transactions": [_transaction("sig-recovered")]}

    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: seen.append(args),
            telemetry=telemetry.append, fetcher=fetcher,
            max_fetch_attempts=3, retry_base_seconds=0,
        )
        coordinator.enqueue([], "sig-recovered", 12, 1.0)
        worker = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(coordinator.queue.join(), timeout=2)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        report = await coordinator.stop()
        assert report["fetch_retry_attempts"] == 1
        assert report["slots_recovered"] == 1
        assert report["terminal_fetch_failures"] == 0

    asyncio.run(scenario())
    assert attempts == 2
    assert [item[1] for item in seen] == ["sig-recovered"]
    assert any(item["status"] == "confirmed_block_fetch_retry" for item in telemetry)


def test_recovery_queue_is_bounded_and_reports_overflow():
    telemetry = []

    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: None, telemetry=telemetry.append,
            fetcher=lambda *args, **kwargs: {"transactions": []},
            max_pending_slots=1,
        )
        coordinator.enqueue([], "sig-1", 1, 1.0)
        coordinator.enqueue([], "sig-2", 2, 2.0)
        assert coordinator.queue.qsize() == 1
        report = await coordinator.stop()
        assert report["queue_overflow"] == 1
        assert report["queued_slots_at_shutdown"] == [1]

    asyncio.run(scenario())
    assert any(item["status"] == "slot_queue_overflow" for item in telemetry)

def test_failed_chain_transaction_is_never_dispatched(monkeypatch):
    monkeypatch.setattr(
        forward_recovery, "events_from_transaction",
        lambda tx: [("create", {"mint": tx["transaction"]["signatures"][0]})],
    )
    seen = []

    async def scenario():
        block = {"transactions": [
            {**_transaction("sig-failed"), "meta": {"err": {"InstructionError": [0, "Custom"]}}},
            _transaction("sig-success"),
        ]}
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", lambda *args: seen.append(args),
            fetcher=lambda *args, **kwargs: block,
        )
        coordinator.enqueue([], "sig-failed", 90, 1.0)
        worker = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(coordinator.queue.join(), timeout=2)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)

    asyncio.run(scenario())
    assert [item[1] for item in seen] == ["sig-success"]


def test_dispatch_failure_quarantines_slot_and_worker_continues(monkeypatch):
    monkeypatch.setattr(
        forward_recovery, "events_from_transaction",
        lambda tx: [("create", {"mint": tx["transaction"]["signatures"][0]})],
    )
    seen = []
    telemetry = []

    def dispatch(events, signature, *args):
        if signature == "sig-bad":
            raise ValueError("test dispatch failure")
        seen.append(signature)

    def fetcher(slot, api_key, delay_seconds=0):
        signature = "sig-bad" if slot == 91 else "sig-good"
        return {"transactions": [_transaction(signature)]}

    async def scenario():
        coordinator = forward_recovery.ForwardSlotRecovery(
            "test-key", dispatch, telemetry=telemetry.append, fetcher=fetcher,
        )
        coordinator.enqueue([], "sig-bad", 91, 1.0)
        coordinator.enqueue([], "sig-good", 92, 2.0)
        worker = asyncio.create_task(coordinator.run())
        await asyncio.wait_for(coordinator.queue.join(), timeout=2)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        report = await coordinator.stop()
        assert report["dispatch_failures"] == 1
        assert report["slots_recovered"] == 1

    asyncio.run(scenario())
    assert seen == ["sig-good"]
    assert any(item["status"] == "canonical_event_dispatch_failed" for item in telemetry)


def test_confirmed_slot_range_helper_excludes_skipped_slots():
    from pumpbot.slot_order import fetch_confirmed_slots
    import json
    class Response:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def read(self): return json.dumps({"result":[100,102,104]}).encode()
    slots=fetch_confirmed_slots(100,104,"key",opener=lambda *args,**kwargs:Response())
    assert slots == [100,102,104]

def test_range_reconciliation_dispatches_produced_slots_in_order_and_advances_watermark(monkeypatch):
    monkeypatch.setattr(forward_recovery, "events_from_transaction",
        lambda tx: [("create", {"mint": tx["transaction"]["signatures"][0]})])
    seen = []
    blocks = {20: {"transactions": [_transaction("s20")]}, 22: {"transactions": [_transaction("s22")]}}
    async def scenario():
        c = forward_recovery.ForwardSlotRecovery("key", lambda *a: seen.append(a),
            fetcher=lambda slot,*args,**kwargs: blocks[slot],
            slot_range_fetcher=lambda start,end,key: [20,22], initial_watermark=19)
        report=await c.reconcile_range(22)
        assert report["recovered"] == [20,22]
        assert report["watermark"] == 22
        assert c.coverage_ranges[-1]["produced_slots"] == [20,22]
        assert c.coverage_ranges[-1]["non_produced_slots"] == [21]
        assert c.coverage_ranges[-1]["completed_slots"] == [20,22]
    asyncio.run(scenario())
    assert [x[1] for x in seen] == ["s20","s22"]


def test_range_reconciliation_failure_does_not_advance_watermark():
    async def scenario():
        c=forward_recovery.ForwardSlotRecovery("key",lambda *a:None,
            fetcher=lambda *args,**kwargs: (_ for _ in ()).throw(RuntimeError("RPC fail")),
            slot_range_fetcher=lambda *args:[30], initial_watermark=29,
            max_fetch_attempts=1,retry_base_seconds=0)
        try:
            await c.reconcile_range(30)
        except RuntimeError:
            pass
        else:
            assert False, "failure expected"
        assert c.watermark == 29
    asyncio.run(scenario())


def test_dispatch_signature_ledger_persists_across_recovery_instances(tmp_path, monkeypatch):
    monkeypatch.setattr(forward_recovery, "events_from_transaction", lambda tx: [("create", {"mint": "mint"})])
    ledger = str(tmp_path / "recovery-ledger.json")
    block = {"transactions": [_transaction("ledger-sig")]}
    calls = []
    async def scenario():
        first = forward_recovery.ForwardSlotRecovery("key", lambda *a: calls.append(a), fetcher=lambda *a,**kw:block, recovery_state_path=ledger)
        first.enqueue([], "ledger-sig", 50, 1.0)
        worker=asyncio.create_task(first.run()); await asyncio.wait_for(first.queue.join(), timeout=2)
        worker.cancel(); await asyncio.gather(worker, return_exceptions=True)
        second = forward_recovery.ForwardSlotRecovery("key", lambda *a: calls.append(a), fetcher=lambda *a,**kw:block, recovery_state_path=ledger)
        second.enqueue([], "ledger-sig", 50, 2.0)
        worker=asyncio.create_task(second.run()); await asyncio.wait_for(second.queue.join(), timeout=2)
        worker.cancel(); await asyncio.gather(worker, return_exceptions=True)
    asyncio.run(scenario())
    assert len(calls) == 1


def test_range_reconciliation_rejects_invalid_slot_result_without_watermark_advance():
    async def scenario():
        c=forward_recovery.ForwardSlotRecovery("key",lambda *a:None,
            fetcher=lambda *a,**kw:{"transactions":[]},
            slot_range_fetcher=lambda *args:[31,31],initial_watermark=30)
        try:
            await c.reconcile_range(31)
        except RuntimeError:
            pass
        else:
            assert False, "duplicate slots must be rejected"
        assert c.watermark == 30
    asyncio.run(scenario())


def test_retry_unresolved_requeues_bounded_slots():
    c=forward_recovery.ForwardSlotRecovery("key",lambda *a:None,
        fetcher=lambda *a,**kw:{"transactions":[]},max_pending_slots=2)
    c.unresolved_slots.update([4,5,6])
    queued=c.retry_unresolved(limit=2)
    assert queued == [4,5]
    assert c.pending_slots == {4,5}
    assert c.unresolved_slots == {4,5,6}


def test_quarantined_slot_clears_quarantine_after_repair(monkeypatch):
    monkeypatch.setattr(forward_recovery, "events_from_transaction",
        lambda tx: [("create", {"mint": tx["transaction"]["signatures"][0]})])
    calls={"n":0}
    def dispatch(*args):
        calls["n"]+=1
        if calls["n"]==1: raise RuntimeError("temporary")
    async def scenario():
        c=forward_recovery.ForwardSlotRecovery("key",dispatch,
            fetcher=lambda *a,**kw:{"transactions":[_transaction("repair-sig")]})
        c.enqueue([], "repair-sig", 70, 1.0)
        worker=asyncio.create_task(c.run())
        await asyncio.wait_for(c.queue.join(),timeout=2)
        assert 70 in c.quarantined_slots and 70 in c.unresolved_slots
        c.retry_unresolved()
        await asyncio.wait_for(c.queue.join(),timeout=2)
        worker.cancel(); await asyncio.gather(worker,return_exceptions=True)
        assert 70 not in c.quarantined_slots
        assert 70 not in c.unresolved_slots
        assert c.completed_slots == {70}
    asyncio.run(scenario())


def test_completed_slots_restored_from_ledger_and_worker_skips_replay(tmp_path, monkeypatch):
    monkeypatch.setattr(forward_recovery, "events_from_transaction", lambda tx: [("create", {"mint": "mint"})])
    ledger = str(tmp_path / "ledger.json")
    block = {"transactions": [_transaction("persisted-sig")]}
    calls = []
    async def scenario():
        first = forward_recovery.ForwardSlotRecovery("key", lambda *a: calls.append(a), fetcher=lambda *a, **kw: block, recovery_state_path=ledger)
        first.enqueue([], "persisted-sig", 81, 1.0)
        worker = asyncio.create_task(first.run())
        await asyncio.wait_for(first.queue.join(), timeout=2)
        worker.cancel(); await asyncio.gather(worker, return_exceptions=True)
        second = forward_recovery.ForwardSlotRecovery("key", lambda *a: calls.append(a), fetcher=lambda *a, **kw: block, recovery_state_path=ledger)
        assert 81 in second.completed_slots
        assert second.processed_slots[81] is True
        second.enqueue([], "persisted-sig", 81, 2.0)
        assert second.queue.empty()
        assert len(calls) == 1
    asyncio.run(scenario())


def test_range_reconciliation_uses_persisted_completed_slot_without_replay(tmp_path, monkeypatch):
    monkeypatch.setattr(forward_recovery, "events_from_transaction", lambda tx: [("create", {"mint": "mint"})])
    ledger = str(tmp_path / "ledger.json")
    continuity = str(tmp_path / "continuity.json")
    calls=[]
    async def scenario():
        first=forward_recovery.ForwardSlotRecovery("key", lambda *a: calls.append(a), fetcher=lambda *a,**kw:{"transactions": [_transaction("done-sig")]}, recovery_state_path=ledger, continuity_state_path=continuity, initial_watermark=9)
        first.completed_slots.add(10); first.dispatched_signatures.add("done-sig"); first._save_recovery_ledger()
        second=forward_recovery.ForwardSlotRecovery("key", lambda *a: calls.append(a), fetcher=lambda *a,**kw:{"transactions": [_transaction("done-sig")]}, slot_range_fetcher=lambda *a:[10], recovery_state_path=ledger, continuity_state_path=continuity, initial_watermark=9)
        result=await second.reconcile_range(10)
        assert result["watermark"] == 10
        assert result["recovered"] == []
        assert second.coverage_ranges[-1]["completed_slots"] == [10]
        assert calls == []
    asyncio.run(scenario())


def test_worker_and_range_share_authoritative_completion_set(monkeypatch):
    monkeypatch.setattr(forward_recovery, "events_from_transaction", lambda tx: [("create", {"mint": "mint"})])
    calls=[]
    async def scenario():
        block={"transactions": [_transaction("same-sig")]}
        c=forward_recovery.ForwardSlotRecovery("key", lambda *a: calls.append(a), fetcher=lambda *a,**kw:block, slot_range_fetcher=lambda *a:[12], initial_watermark=11)
        c.enqueue([], "same-sig", 12, 1.0)
        worker=asyncio.create_task(c.run())
        await asyncio.wait_for(c.queue.join(),timeout=2)
        result=await c.reconcile_range(12)
        worker.cancel(); await asyncio.gather(worker,return_exceptions=True)
        assert len(calls)==1
        assert result["watermark"]==12
        assert result["recovered"]==[]
    asyncio.run(scenario())
