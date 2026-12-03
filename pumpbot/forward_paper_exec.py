"""Causal transaction adapter for independent paper execution wallets."""
from __future__ import annotations
import hashlib, json
from collections import OrderedDict
from .live_exec_sim import VirtualWallet, Intent


class ForwardPaperExecutionCoordinator:
    """Apply canonical decoded events to isolated virtual wallets; never submits live orders."""
    def __init__(self, wallets: dict[str, VirtualWallet], *, signature_capacity: int=100_000):
        if not wallets or signature_capacity < 1:
            raise ValueError("wallet map and positive signature capacity required")
        if any(key != wallet.lane for key, wallet in wallets.items()):
            raise ValueError("wallet key/lane mismatch")
        self.wallets=dict(wallets)
        self.signature_capacity=signature_capacity
        self.signatures=OrderedDict()
        self.applied_transactions=0
        self.duplicate_transactions=0
        self.conflicts=0
        self.results=[]

    def submit(self, intent: Intent):
        wallet=self.wallets.get(intent.lane)
        if wallet is None:
            return False
        return wallet.submit(intent)

    @staticmethod
    def _digest(events):
        canonical=json.dumps(events,sort_keys=True,separators=(",",":"),default=str)
        return hashlib.sha256(canonical.encode()).hexdigest()

    def process_transaction(self, events, signature: str, slot: int, received_ms: int):
        if not signature or not isinstance(signature,str):
            raise ValueError("transaction signature required")
        if isinstance(slot,bool) or not isinstance(slot,int) or slot<=0:
            raise ValueError("positive confirmed slot required")
        if isinstance(received_ms,bool) or not isinstance(received_ms,int) or received_ms<0:
            raise ValueError("received_ms must be a nonnegative integer")
        payload=list(events)
        if any(not isinstance(item,(list,tuple)) or len(item)!=2 or
               not isinstance(item[0],str) or not isinstance(item[1],dict) for item in payload):
            raise ValueError("decoded events must be (kind, object) pairs")
        digest=self._digest(payload)
        prior=self.signatures.get(signature)
        if prior is not None:
            self.duplicate_transactions+=1
            if prior!=digest:
                self.conflicts+=1
                return {"status":"conflict","signature":signature,"slot":slot}
            return {"status":"duplicate","signature":signature,"slot":slot}
        outcomes=[]
        for kind,event in payload:
            # Only Pump.fun trade events represent executable reserve snapshots.
            # Create/metadata events must never be considered virtual fill candidates.
            if kind != "trade":
                continue
            for lane,wallet in self.wallets.items():
                result=wallet.event(event,received_ms,slot,signature)
                if result is not None:
                    outcomes.append({"lane":lane,"kind":kind,**result})
        self.signatures[signature]=digest
        self.signatures.move_to_end(signature)
        while len(self.signatures)>self.signature_capacity:
            self.signatures.popitem(last=False)
        self.applied_transactions+=1
        record={"status":"applied","signature":signature,"slot":slot,"received_ms":received_ms,"outcomes":outcomes}
        self.results.append(record)
        return record

    def snapshot(self):
        return {"schema_version":1,"applied_transactions":self.applied_transactions,
                "duplicate_transactions":self.duplicate_transactions,"conflicts":self.conflicts,
                "wallets":{lane:wallet.snapshot() for lane,wallet in self.wallets.items()},
                "signatures":list(self.signatures.items())}

    @classmethod
    def from_snapshot(cls,state,*,signature_capacity=100_000):
        if not isinstance(state,dict) or state.get("schema_version")!=1:
            raise ValueError("unsupported coordinator snapshot schema")
        expected={"schema_version","applied_transactions","duplicate_transactions","conflicts","wallets","signatures"}
        if set(state)!=expected or not isinstance(state["wallets"],dict) or not isinstance(state["signatures"],list):
            raise ValueError("coordinator snapshot fields invalid")
        wallets={lane:VirtualWallet.from_snapshot(saved) for lane,saved in state["wallets"].items()}
        obj=cls(wallets,signature_capacity=signature_capacity)
        for item in state["signatures"]:
            if not isinstance(item,(list,tuple)) or len(item)!=2 or not isinstance(item[0],str) or not isinstance(item[1],str):
                raise ValueError("invalid coordinator signature cache")
            obj.signatures[item[0]]=item[1]
        if len(obj.signatures)>signature_capacity:
            raise ValueError("snapshot signature cache exceeds configured capacity")
        for field in ("applied_transactions","duplicate_transactions","conflicts"):
            value=state[field]
            if isinstance(value,bool) or not isinstance(value,int) or value<0:
                raise ValueError("invalid coordinator counter")
            setattr(obj,field,value)
        return obj
