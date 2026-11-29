"""Websocket feed: logsSubscribe(mentions=[pump program]) on every FEED_WS_URLS endpoint at once, de-duplicated.

Running 2+ endpoints is the cheapest way to cut lag and survive one provider dropping. URLs may contain API keys;
they are only ever logged redacted.
"""
from __future__ import annotations

import asyncio
import json
import time
from collections import OrderedDict

import websockets

from .config import redact
from .events import events_from_logs

PUMP_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"


class Feed:
    def __init__(self, urls: list[str], on_events, log=print, on_telemetry=None):
        self.urls, self.on_events, self.log = urls, on_events, log
        self.on_telemetry = on_telemetry
        self.seen: OrderedDict = OrderedDict()
        self.last_msg: dict[str, float] = {}
        self.msgs: dict[str, int] = {}
        self.connections: dict[str, int] = {}
        self.disconnects: dict[str, int] = {}
        self.duplicates = 0
        self.signatures = 0
        self.decoded_events = 0
        self.notification_count = 0
        self._connected_at: dict[str, float] = {}
        self._disconnected_at: dict[str, float] = {}

    def _telemetry(self, name, status, **fields):
        record = {"endpoint": name, "status": status, "at_ms": int(time.time() * 1000), **fields}
        if self.on_telemetry:
            self.on_telemetry(record)

    def snapshot(self):
        return {"endpoint_messages": dict(self.msgs), "connections": dict(self.connections),
                "disconnects": dict(self.disconnects), "duplicate_signatures": self.duplicates,
                "unique_signatures": self.signatures, "decoded_events": self.decoded_events,
                "notifications": self.notification_count, "last_message_epoch": dict(self.last_msg)}

    def _dedupe(self, sig: str) -> bool:
        if sig in self.seen:
            return False
        self.seen[sig] = 1
        if len(self.seen) > 200_000:
            for _ in range(20_000):
                self.seen.popitem(last=False)
        return True

    async def _one(self, url: str):
        name = redact(url)
        backoff = 1
        while True:
            try:
                async with websockets.connect(url, max_size=2 ** 24, ping_interval=20, ping_timeout=20, close_timeout=5) as ws:
                    await ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "logsSubscribe",
                                              "params": [{"mentions": [PUMP_PROGRAM]}, {"commitment": "processed"}]}))
                    now = time.time()
                    gap_seconds = (now - self._disconnected_at.pop(name)) if name in self._disconnected_at else None
                    self.connections[name] = self.connections.get(name, 0) + 1
                    self._connected_at[name] = now
                    self._telemetry(name, "connected", reconnect=gap_seconds is not None, gap_seconds=gap_seconds, connection_count=self.connections[name])
                    self.log(f"feed connected: {name}")
                    backoff = 1
                    async for raw in ws:
                        recv = time.time()
                        self.last_msg[name] = recv
                        self.msgs[name] = self.msgs.get(name, 0) + 1
                        m = json.loads(raw)
                        res = (m.get("params") or {}).get("result")
                        if not res:
                            continue
                        v = res.get("value") or {}
                        if v.get("err") is not None:
                            continue
                        sig = v.get("signature")
                        self.notification_count += 1
                        if not sig:
                            self._telemetry(name, "notification_without_signature")
                            continue
                        if not self._dedupe(sig):
                            self.duplicates += 1
                            self._telemetry(name, "duplicate_signature", signature=sig)
                            continue
                        self.signatures += 1
                        evs = events_from_logs(v.get("logs") or [])
                        if evs:
                            self.decoded_events += len(evs)
                            self.on_events(evs, sig, (res.get("context") or {}).get("slot"), recv)
                            self._telemetry(name, "decoded", signature=sig, slot=(res.get("context") or {}).get("slot"), event_count=len(evs))
                        else:
                            self._telemetry(name, "signature_no_decoded_events", signature=sig)
                    # A clean websocket close is still a feed interruption; retry and account for it.
                    self.disconnects[name] = self.disconnects.get(name, 0) + 1
                    self._disconnected_at[name] = time.time()
                    self._telemetry(name, "disconnected", error_type="WebSocketClosed", retry_seconds=backoff,
                                    disconnect_count=self.disconnects[name])
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.disconnects[name] = self.disconnects.get(name, 0) + 1
                self._disconnected_at[name] = time.time()
                self._telemetry(name, "disconnected", error_type=type(e).__name__, retry_seconds=backoff,
                                disconnect_count=self.disconnects[name])
                self.log(f"feed {name} dropped: {type(e).__name__}; reconnect in {backoff}s")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)

    async def run(self):
        await asyncio.gather(*(self._one(u) for u in self.urls))
