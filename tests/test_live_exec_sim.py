import pytest
from pumpbot.live_exec_sim import Intent, VirtualWallet

def ev(mint="M",q=100,t=1000):
    return {"mint":mint,"quote_reserves":q,"token_reserves":t,"fee_bps":100,"creator_fee_bps":50}

def test_no_fill_before_delay_or_wrong_mint():
    w=VirtualWallet("A",10); i=Intent("A","M","buy",1000,500,1)
    assert w.submit(i)
    assert w.event(ev("X"),1500,1) is None
    assert w.event(ev(),1499,1) is None
    assert w.event(ev(),1500,1)

def test_entry_exit_are_market_event_fills_and_costs():
    w=VirtualWallet("A",10,gas_quote=.001)
    assert w.submit(Intent("A","M","buy",1000,100,1))
    buy=w.event(ev(),1100,10,"sig1")
    assert buy["side"]=="buy" and buy["token_amount"]>0
    assert w.position
    assert w.submit(Intent("A","M","sell",2000,100,0))
    sell=w.event(ev(q=120,t=1000),2100,11,"sig2")
    assert sell["side"]=="sell" and sell["gas_quote"]==.001
    assert not w.position and w.closed==1

def test_expired_order_does_not_fill():
    w=VirtualWallet("A",10)
    w.submit(Intent("A","M","buy",1000,100,1,expires_ms=500))
    assert w.event(ev(),1601,2) is None
