"""Causal, paper-only execution primitives for forward event observations."""
from __future__ import annotations
from dataclasses import dataclass, asdict
import json, os, math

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
    created_slot: int = 0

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
    """Independent wallet; reserve-derived fills are reference fills, not chain execution."""
    def __init__(self, lane: str, initial_quote: float, gas_quote: float=0.00002):
        if not math.isfinite(initial_quote) or initial_quote < 0 or not math.isfinite(gas_quote) or gas_quote < 0:
            raise ValueError("Balances and gas must be finite and nonnegative")
        self.lane=lane; self.initial=float(initial_quote); self.balance=float(initial_quote)
        self.gas_quote=float(gas_quote); self.position=None; self.orders=[]; self.fills=[]
        self.realized=0.0; self.closed=0; self.pending=None

    def submit(self, intent: Intent):
        if (intent.side not in ("buy","sell") or not all(math.isfinite(x) for x in
            (intent.amount_quote,intent.delay_ms,intent.expires_ms,intent.created_ms)) or
            intent.amount_quote < 0 or intent.delay_ms < 0 or intent.expires_ms < 0 or
            isinstance(intent.created_slot, bool) or not isinstance(intent.created_slot, int) or intent.created_slot < 0):
            return False
        if self.pending or (intent.side=="buy" and self.position) or (intent.side=="sell" and not self.position):
            return False
        self.pending=intent
        self.orders.append({**asdict(intent), "status":"pending", "submitted_ms":intent.created_ms})
        return True

    def _resolve_order(self, status: str, *, resolved_ms: int | None=None, reason: str=""):
        if not self.orders or self.orders[-1].get("status") != "pending":
            raise RuntimeError("pending order ledger record missing")
        record=self.orders[-1]
        record["status"]=status
        if resolved_ms is not None: record["resolved_ms"]=resolved_ms
        if reason: record["reason"]=reason

    def _record_nonfill(self, reason: str, received_ms: int, slot: int,
                        signature: str = "", event_timestamp=None):
        if not self.orders or self.orders[-1].get("status") != "pending":
            return
        record = self.orders[-1]
        counts = record.setdefault("non_fill_rejections", {})
        counts[reason] = int(counts.get(reason, 0)) + 1
        record["last_non_fill"] = {
            "reason": reason, "received_ms": received_ms, "slot": slot,
            "signature": signature,
            "event_timestamp": event_timestamp,
        }

    def event(self, ev: dict, received_ms: int, slot: int, signature: str=""):
        i=self.pending
        if not i or ev.get("mint")!=i.mint: return None
        deadline=i.created_ms+i.delay_ms+i.expires_ms
        if received_ms>deadline:
            self.pending=None
            self._resolve_order("expired", resolved_ms=received_ms, reason="order_window_elapsed")
            return {"status":"expired","reason":"order_window_elapsed","lane":i.lane,"mint":i.mint,"side":i.side}
        if received_ms<i.created_ms+i.delay_ms:
            self._record_nonfill("received_before_delay", received_ms, slot, signature, ev.get("timestamp"))
            return None
        # A bot that only receives a confirmed block cannot submit into another
        # transaction already included in that same block. Require a later slot.
        if slot <= i.created_slot:
            self._record_nonfill("same_or_older_slot", received_ms, slot, signature, ev.get("timestamp"))
            return None
        # Chain time must also be after the order became eligible. This prevents
        # delayed block recovery from turning already-mined transactions into fills.
        event_timestamp = ev.get("timestamp")
        if event_timestamp is not None:
            if (isinstance(event_timestamp, bool) or not isinstance(event_timestamp, (int, float))
                    or not math.isfinite(event_timestamp) or event_timestamp <= 0):
                self._record_nonfill("invalid_event_timestamp", received_ms, slot, signature, event_timestamp)
                return None
            if event_timestamp * 1000 < i.created_ms + i.delay_ms:
                self._record_nonfill("chain_timestamp_before_eligibility", received_ms, slot, signature, event_timestamp)
                return None
        q=float(ev.get("quote_reserves") or ev.get("virtual_sol_reserves") or 0)
        t=float(ev.get("token_reserves") or ev.get("virtual_token_reserves") or 0)
        if not math.isfinite(q) or not math.isfinite(t) or q<=0 or t<=0:
            self._record_nonfill("missing_or_invalid_reserves", received_ms, slot, signature, ev.get("timestamp"))
            return None
        fee_bps=max(0.0,float(ev.get("fee_bps",0))+float(ev.get("creator_fee_bps",0)))
        if not math.isfinite(fee_bps) or fee_bps>=10000:
            self.pending=None
            self._resolve_order("rejected", resolved_ms=received_ms, reason="invalid_fee_rate")
            return {"status":"rejected","reason":"invalid_fee_rate","lane":i.lane,"mint":i.mint,"side":i.side}
        fee=fee_bps/10000
        if i.side=="buy":
            spend=i.amount_quote
            if spend<=0 or spend+self.gas_quote>self.balance:
                self.pending=None; self._resolve_order("rejected", resolved_ms=received_ms, reason="insufficient_virtual_balance"); return {"status":"rejected","reason":"insufficient_virtual_balance","lane":i.lane,"mint":i.mint,"side":i.side}
            # Pump.fun event reserves are raw units: lamports for SOL and
            # 1e-6 token base units. Wallet balances/intents are human SOL.
            # Normalize both sides before applying the constant-product curve.
            quote_in_lamports=spend*1_000_000_000*(1-fee)
            tokens_raw=t*quote_in_lamports/(q+quote_in_lamports)
            tokens=tokens_raw/1_000_000
            if tokens<=0:
                self._record_nonfill("zero_token_output", received_ms, slot, signature, ev.get("timestamp"))
                return None
            self.balance-=spend+self.gas_quote
            entry_price=spend/tokens
            f=Fill(i.lane,i.mint,"buy",i.created_ms,received_ms,slot,spend,tokens,entry_price,spend*fee,self.gas_quote,signature)
            self.position={"mint":i.mint,"tokens":tokens,"cost":spend+self.gas_quote,"entry_price":entry_price,"entry_ms":received_ms}
        else:
            pos=self.position
            if not pos or pos["mint"]!=i.mint:
                self.pending=None; self._resolve_order("rejected", resolved_ms=received_ms, reason="position_mismatch"); return {"status":"rejected","reason":"position_mismatch","lane":i.lane,"mint":i.mint,"side":i.side}
            tokens=pos["tokens"]
            tokens_raw=tokens*1_000_000
            gross_lamports=q*tokens_raw/(t+tokens_raw)
            gross=gross_lamports/1_000_000_000
            fee_quote=gross*fee
            net=gross-fee_quote-self.gas_quote
            self.balance+=net
            pnl=net-pos["cost"]
            f=Fill(i.lane,i.mint,"sell",i.created_ms,received_ms,slot,gross,tokens,gross/tokens if tokens else 0,fee_quote,self.gas_quote,signature)
            self.realized+=pnl; self.closed+=1
            self.position=None
        record=asdict(f)
        if i.side=="sell": record["pnl_quote"]=pnl
        self.fills.append(record); self.pending=None
        self._resolve_order("filled", resolved_ms=received_ms)
        return record

    def expire_pending(self, now_ms: int):
        """Expire an order on the timer even when its mint receives no more events."""
        if isinstance(now_ms, bool) or not isinstance(now_ms, int) or now_ms < 0:
            raise ValueError("expiry timestamp must be a nonnegative integer")
        intent = self.pending
        if intent is None or now_ms <= intent.created_ms + intent.delay_ms + intent.expires_ms:
            return None
        self.pending = None
        self._resolve_order("expired", resolved_ms=now_ms, reason="order_window_elapsed")
        return {"status":"expired","lane":intent.lane,"mint":intent.mint,
                "side":intent.side,"reason":"order_window_elapsed"}

    def snapshot(self):
        """Serializable complete wallet state for restart-safe paper sessions."""
        return {
            "schema_version": 1, "lane": self.lane, "initial": self.initial,
            "balance": self.balance, "gas_quote": self.gas_quote,
            "position": self.position, "orders": self.orders, "fills": self.fills,
            "realized": self.realized, "closed": self.closed,
            "pending": asdict(self.pending) if self.pending else None,
        }

    def save_state(self, path: str):
        """Atomically persist wallet state to a local JSON snapshot."""
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf8") as handle:
            json.dump(self.snapshot(), handle, sort_keys=True, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)

    @classmethod
    def from_snapshot(cls, state: dict):
        if not isinstance(state, dict) or state.get("schema_version") != 1:
            raise ValueError("unsupported wallet snapshot schema")
        expected={"schema_version","lane","initial","balance","gas_quote","position","orders","fills","realized","closed","pending"}
        if set(state) != expected:
            raise ValueError("wallet snapshot fields mismatch")
        lane = state.get("lane")
        if not isinstance(lane, str) or not lane.strip():
            raise ValueError("invalid lane in wallet snapshot")
        initial, gas = state.get("initial"), state.get("gas_quote")
        wallet = cls(lane, initial, gas)
        balance, realized, closed = state.get("balance"), state.get("realized"), state.get("closed")
        numeric = (balance, realized)
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in numeric):
            raise ValueError("invalid financial state in wallet snapshot")
        if balance < 0 or not isinstance(closed, int) or isinstance(closed, bool) or closed < 0:
            raise ValueError("invalid balance or closed-trade count")
        orders, fills = state.get("orders", []), state.get("fills", [])
        if not isinstance(orders, list) or not isinstance(fills, list):
            raise ValueError("invalid order/fill history in wallet snapshot")
        if any(not isinstance(x, dict) for x in orders + fills):
            raise ValueError("order/fill records must be objects")
        if any(x.get("status") not in ("pending","filled","expired","rejected","cancelled") for x in orders):
            raise ValueError("invalid order state in wallet snapshot")
        position = state.get("position")
        if position is not None:
            if not isinstance(position, dict) or not isinstance(position.get("mint"), str):
                raise ValueError("invalid position snapshot")
            for field in ("tokens", "cost", "entry_price", "entry_ms"):
                value = position.get(field)
                if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                    raise ValueError("invalid position numeric field")
            if position["tokens"] <= 0 or position["cost"] < 0 or position["entry_price"] <= 0:
                raise ValueError("invalid position values")
        pending = state.get("pending")
        if sum(x.get("status")=="pending" for x in orders) != int(pending is not None):
            raise ValueError("pending order ledger/snapshot mismatch")
        if pending is not None:
            if not isinstance(pending, dict):
                raise ValueError("invalid pending intent snapshot")
            try:
                intent = Intent(**pending)
            except (TypeError, ValueError) as exc:
                raise ValueError("invalid pending intent snapshot") from exc
            if (not isinstance(intent.lane, str) or not intent.lane or
                not isinstance(intent.mint, str) or not intent.mint or
                intent.side not in ("buy", "sell") or
                not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
                        for x in (intent.created_ms, intent.delay_ms, intent.amount_quote, intent.expires_ms)) or
                intent.delay_ms < 0 or intent.expires_ms < 0 or intent.amount_quote < 0):
                raise ValueError("invalid pending intent values")
        wallet.balance=float(balance); wallet.realized=float(realized); wallet.closed=closed
        wallet.position=position; wallet.orders=orders; wallet.fills=fills
        wallet.pending=pending and intent
        if wallet.pending and wallet.pending.lane != lane:
            raise ValueError("pending intent lane mismatch")
        if wallet.position and wallet.pending and wallet.pending.side == "buy":
            raise ValueError("buy intent cannot coexist with an open position")
        if not wallet.position and wallet.pending and wallet.pending.side == "sell":
            raise ValueError("sell intent requires an open position")
        return wallet
    @classmethod
    def load_state(cls, path: str):
        with open(path, "r", encoding="utf8") as handle:
            state=json.load(handle)
        return cls.from_snapshot(state)

    def summary(self):
        sells=[x for x in self.fills if x["side"]=="sell"]
        wins=sum(x.get("pnl_quote",0)>0 for x in sells)
        return {"lane":self.lane,"starting_balance":self.initial,"balance":self.balance,
                "realized_pnl":self.realized,"closed_trades":self.closed,"wins":wins,
                "open_position":self.position,"pending_order":asdict(self.pending) if self.pending else None,
                "fills":self.fills}

class JSONL:
    def __init__(self,path): self.path=path
    def write(self,obj):
        os.makedirs(os.path.dirname(self.path) or ".",exist_ok=True)
        with open(self.path,"a",encoding="utf8") as f: f.write(json.dumps(obj,sort_keys=True)+"\n")
