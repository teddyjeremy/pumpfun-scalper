"""Atomic restart snapshots for paper research-lane state; no execution authority."""
from __future__ import annotations
import json, os, tempfile

SCHEMA = 1

def _plain(value):
    if isinstance(value, set): return {"__set__": sorted(value)}
    if isinstance(value, dict): return {str(k): _plain(v) for k,v in value.items()}
    if isinstance(value, (list, tuple)): return [_plain(v) for v in value]
    return value

def _restore(value):
    if isinstance(value, dict) and set(value) == {"__set__"}: return set(value["__set__"])
    if isinstance(value, dict): return {k:_restore(v) for k,v in value.items()}
    if isinstance(value,list): return [_restore(v) for v in value]
    return value

class PaperLaneStateStore:
    """Persists selected lane state atomically; writes do not make callbacks atomic."""
    def __init__(self,path):
        if not path: raise ValueError("snapshot path required")
        self.path=path
    def load(self):
        if not os.path.exists(self.path): return None
        try:
            with open(self.path,encoding="utf8") as f: payload=json.load(f)
            if payload.get("schema") != SCHEMA or not isinstance(payload.get("state"),dict):
                raise ValueError("invalid snapshot schema")
            return _restore(payload["state"])
        except Exception as exc: raise RuntimeError(f"paper lane snapshot corrupt: {exc}") from exc
    def save(self,state):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)),exist_ok=True)
        fd,tmp=tempfile.mkstemp(prefix=os.path.basename(self.path)+".",suffix=".tmp",dir=os.path.dirname(os.path.abspath(self.path)))
        try:
            with os.fdopen(fd,"w",encoding="utf8") as f:
                json.dump({"schema":SCHEMA,"state":_plain(state)},f,sort_keys=True,allow_nan=False)
                f.flush();os.fsync(f.fileno())
            os.replace(tmp,self.path)
            try:
                dfd=os.open(os.path.dirname(os.path.abspath(self.path)),os.O_RDONLY)
                try:os.fsync(dfd)
                finally:os.close(dfd)
            except OSError: pass
        finally:
            if os.path.exists(tmp): os.unlink(tmp)


def snapshot_lane(lane):
    out={}
    for attr in ("pending","position","locked_wallets","used_mints"):
        if hasattr(lane,attr): out[attr]=getattr(lane,attr)
    return out

def restore_lane(lane,state):
    if not isinstance(state,dict): raise ValueError("invalid lane state")
    for attr,value in state.items():
        if attr not in ("pending","position","locked_wallets","used_mints") or not hasattr(lane,attr):
            raise ValueError("unexpected lane-state field")
        setattr(lane,attr,value)
