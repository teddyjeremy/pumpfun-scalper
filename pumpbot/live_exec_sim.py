"""Causal paper execution primitives for forward Pump event observations.

This module never signs, sends, or requests transactions. Strategy signals are supplied
as intents; fills require a later eligible observed market event.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from typing import Optional
import json, os, time

@dataclass
class Intent:
    lane: str
    mint: str
    side: str
    created_ms: int
    delay_ms: int
    amount_quote: float
    trigger: str = "signal"
    expires_ms: int = 3000

@dataclass
class Fill:
    lane: str
    mint: str
    side: str
    intent_ms: int
    fill_ms: int
    slot: int
    quote_amount: float
    token_amount: float
    price: float
    fees_quote: float
    gas_quote: float
    event_signature: str = ""
    status: str = "filled"

class VirtualWallet:
    def __init__(self, lane: str, initial_quote: float, gas_quote: float=0.00002):
        self.lane=lane; self.initial=initial_quote; self.balance=initial_quote
        self.gas_quote=gas_quote; self.position=None; self.orders=[]; self.fills=[]
        self.realized=0.0; self.closed=0; self.pending=None
    def submit(self, intent: Intent):
        if self.pending or (intent.side=="buy" and self.position) or (intent.side=="sell" and not self.position):
            return False
        self.pending=intent; return True
    def event(self, ev: dict, received_ms: int, slot: int, signature: str=""):
        i=self.pending
        if not i or ev.get("mint")!=i.mint: return None
        eligible=i.created_ms+i.delay_ms
        if received_ms<eligible: return None\n        if received_ms>eligible+i.expires_ms:\n            self.pending=None\n            return {"status":"expired","reason":"order_window_elapsed"}
        # Avoid same timestamp and same-slot retrospective assumptions; this observed
        # event is a market reference, not an assertion that our tx was included.
        q=float(ev.get("quote_reserves") or ev.get("virtual_sol_reserves") or 0)
        t=float(ev.get("token_reserves") or ev.get("virtual_token_reserves") or 0)
        if q<=0 or t<=0: return None
        spot=q/t
        fee_bps=float(ev.get("fee_bps",0))+float(ev.get("creator_fee_bps",0))
        fee=max(0.0,fee_bps)/10000
        if i.side=="buy":
            spend=i.amount_quote
            if spend<=0 or spend+self.gas_quote>self.balance: self.pending=None; return {"status":"rejected","reason":"insufficient_virtual_balance"}
            # Constant-product quote using reserves; conservative fee deducted on input.
            effective=spend*(1-fee); tokens=t*effective/(q+effective)
            if tokens<=0: self.pending=None; return None
            cost=spend+self.gas_quote; self.balance-=cost
            f=Fill(i.lane,i.mint,"buy",i.created_ms,received_ms,slot,spend,tokens,spend/tokens,spend*fee,self.gas_quote,signature)
            self.position={"mint":i.mint,"tokens":tokens,"cost":cost,"entry_price":spend/tokens,"entry_ms":received_ms}
        else:
            pos=self.position
            if not pos or pos["mint"]!=i.mint: self.pending=None; return None
            tokens=pos["tokens"]; effective=tokens*(1-fee)
            quote= q*effective/(t+effective) if effective>0 else 0
            gross=quote; costs=gross*fee+self.gas_quote; net=gross-costs
            self.balance+=net
            f=Fill(i.lane,i.mint,"sell",i.created_ms,received_ms,slot,gross,tokens,gross/tokens,gross*fee,self.gas_quote,signature)
            self.realized+=net-pos["cost"]; self.closed+=1
            self.position=None
        self.fills.append(asdict(f)); self.pending=None
        return asdict(f)
    def summary(self):
        wins=sum(x["side"]=="sell" and x.get("pnl",0)>0 for x in self.fills)
        return {"lane":self.lane,"starting_balance":self.initial,"balance":self.balance,"realized_pnl":self.realized,"closed_trades":self.closed,"open_position":self.position,"pending_order":asdict(self.pending) if self.pending else None,"fills":self.fills}

class JSONL:
    def __init__(self,path): self.path=path
    def write(self,obj):
        os.makedirs(os.path.dirname(self.path) or ".",exist_ok=True)
        with open(self.path,"a",encoding="utf8") as f: f.write(json.dumps(obj,sort_keys=True)+"\n")
