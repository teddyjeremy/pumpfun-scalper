from pumpbot.live_exec_sim import Intent, VirtualWallet
from pumpbot.forward_paper_exec import ForwardPaperExecutionCoordinator


def event(mint="M",q=100,t=1000):
    return {"mint":mint,"quote_reserves":q,"token_reserves":t,"fee_bps":100}


def test_forward_adapter_dispatches_into_isolated_wallets_and_deduplicates():
    a,b=VirtualWallet("A",10),VirtualWallet("B",10)
    adapter=ForwardPaperExecutionCoordinator({"A":a,"B":b})
    assert adapter.submit(Intent("A","M","buy",1000,0,1))
    assert adapter.submit(Intent("B","M","buy",1000,0,2))
    result=adapter.process_transaction([("trade",event())],"sig",4,1000)
    assert result["status"]=="applied"
    assert a.position and b.position
    assert a.position["cost"] != b.position["cost"]
    assert adapter.process_transaction([("trade",event())],"sig",4,1000)["status"]=="duplicate"
    assert adapter.applied_transactions==1 and adapter.duplicate_transactions==1


def test_adapter_detects_signature_payload_conflict():
    adapter=ForwardPaperExecutionCoordinator({"A":VirtualWallet("A",10)})
    assert adapter.process_transaction([("trade",event())],"sig",1,100)["status"]=="applied"
    assert adapter.process_transaction([("trade",event(q=110))],"sig",1,101)["status"]=="conflict"
    assert adapter.conflicts==1


def test_adapter_snapshot_restores_wallets_and_signature_cache():
    adapter=ForwardPaperExecutionCoordinator({"A":VirtualWallet("A",10)})
    adapter.submit(Intent("A","M","buy",100,0,1))
    adapter.process_transaction([("trade",event())],"sig",1,100)
    restored=ForwardPaperExecutionCoordinator.from_snapshot(adapter.snapshot())
    assert restored.wallets["A"].position==adapter.wallets["A"].position
    assert restored.process_transaction([("trade",event())],"sig",1,100)["status"]=="duplicate"


def test_adapter_rejects_bad_wallet_key_and_slot():
    import pytest
    with pytest.raises(ValueError): ForwardPaperExecutionCoordinator({"wrong":VirtualWallet("A",10)})
    adapter=ForwardPaperExecutionCoordinator({"A":VirtualWallet("A",10)})
    with pytest.raises(ValueError): adapter.process_transaction([],"sig",0,1)


def test_adapter_validates_all_events_before_mutating_wallets():
    import pytest
    wallet=VirtualWallet("A",10)
    adapter=ForwardPaperExecutionCoordinator({"A":wallet})
    adapter.submit(Intent("A","M","buy",100,0,1))
    with pytest.raises(ValueError): adapter.process_transaction([("trade",event()),("bad",None)],"sig",1,100)
    assert wallet.position is None
    assert wallet.pending is not None
    assert adapter.applied_transactions==0
