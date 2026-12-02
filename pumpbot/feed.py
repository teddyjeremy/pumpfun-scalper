"""Websocket feed: logsSubscribe(mentions=[pump program]) on every FEED_WS_URLS endpoint at once, de-duplicated.

Running 2+ endpoints is the cheapest way to cut lag and survive one provider dropping. URLs may contain API keys;
they are only ever logged redacted.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections import OrderedDict

import websockets

from .config import redact
from .events import events_from_logs

PUMP_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"


class Feed:
    def __init__(self, urls: list[str], on_events, log=print, on_telemetry=None,
                 include_source_metadata=False, on_reconnect=None):
        self.urls, self.on_events, self.log = urls, on_events, log
        self.on_telemetry = on_telemetry
        self.include_source_metadata = include_source_metadata
        self.on_reconnect = on_reconnect
        self.seen: OrderedDict = OrderedDict()
        self.last_msg: dict[str, float] = {}
        self.msgs: dict[str, int] = {}
        self.connections: dict[str, int] = {}
        self.disconnects: dict[str, int] = {}
        self.duplicates = 0
        self.conflicting_duplicate_signatures = 0
        self.upgraded_signatures = 0
        self.signatures = 0
        self.decoded_events = 0
        self.notification_count = 0
        self._connected_at: dict[str, float] = {}
        self._disconnected_at: dict[str, float] = {}
        self.last_slot: dict[str, int] = {}

    def _telemetry(self, name, status, **fields):
        record = {"endpoint": name, "status": status, "at_ms": int(time.time() * 1000), **fields}
        if self.on_telemetry:
            self.on_telemetry(record)

    def snapshot(self):
        return {"endpoint_messages": dict(self.msgs), "connections": dict(self.connections),
                "disconnects": dict(self.disconnects), "duplicate_signatures": self.duplicates,
                "conflicting_duplicate_signatures": self.conflicting_duplicate_signatures,
                "upgraded_signatures": self.upgraded_signatures,
                "unique_signatures": self.signatures, "decoded_events": self.decoded_events,
                "notifications": self.notification_count, "last_message_epoch": dict(self.last_msg)}

    @staticmethod
    def _payload_fingerprint(events: list[tuple[str, dict]]) -> str:
        # Fingerprint decoded Pump events, not provider-specific raw log lines.
        # Irrelevant program logs can differ while the trade payload is identical.
        payload = json.dumps(events or [], ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _classify_signature(self, sig: str, fingerprint: str, event_count: int = 0) -> str:
        """Classify duplicates; allow an empty notification to be upgraded by decoded events."""
        previous = self.seen.get(sig)
        if previous is not None:
            self.seen.move_to_end(sig)
            if isinstance(previous, tuple):
                previous_fingerprint, previous_count = previous
            else:
                previous_fingerprint, previous_count = previous, 0
            if previous_fingerprint == fingerprint:
                return "duplicate"
            if previous_count == 0 and event_count > 0:
                self.seen[sig] = (fingerprint, event_count)
                return "upgrade"
            return "conflict"
        self.seen[sig] = (fingerprint, event_count)
        if len(self.seen) > 200_000:
            for _ in range(20_000):
                self.seen.popitem(last=False)
        return "new"

    def _dedupe(self, sig: str) -> bool:
        # Backward-compatible helper used by existing tests.
        return self._classify_signature(sig, "", 0) == "new"

    async def _one(self, url: str):
        name = redact(url)
        backoff = 1
        while True:
            session_started = 0.0
            try:
                async with websockets.connect(
                    url, max_size=2 ** 24, ping_interval=20, ping_timeout=120,
                    close_timeout=10, open_timeout=30,
                ) as ws:
                    await ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "logsSubscribe",
                                              "params": [{"mentions": [PUMP_PROGRAM]}, {"commitment": "processed"}]}))
                    now = time.time()
                    session_started = now
                    gap_seconds = (now - self._disconnected_at.pop(name)) if name in self._disconnected_at else None
                    self.connections[name] = self.connections.get(name, 0) + 1
                    self._connected_at[name] = now
                    if gap_seconds is not None and self.on_reconnect:
                        self.on_reconnect(name, self.last_slot.get(name))
                    self._telemetry(name, "connected", reconnect=gap_seconds is not None,
                                    gap_seconds=gap_seconds, last_observed_slot=self.last_slot.get(name),
                                    connection_count=self.connections[name])
                    self.log(f"feed connected: {name}")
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
                        logs = v.get("logs") or []
                        evs = events_from_logs(logs)
                        fingerprint = self._payload_fingerprint(evs)
                        classification = self._classify_signature(sig, fingerprint, len(evs))
                        if classification == "duplicate":
                            self.duplicates += 1
                            self._telemetry(name, "duplicate_signature", signature=sig, payload_fingerprint=fingerprint)
                            continue
                        if classification == "conflict":
                            self.conflicting_duplicate_signatures += 1
                            previous = self.seen.get(sig)
                            previous_fingerprint, previous_count = previous if isinstance(previous, tuple) else (previous, 0)
                            self._telemetry(name, "conflicting_duplicate_signature", signature=sig,
                                            first_payload_fingerprint=previous_fingerprint,
                                            first_event_count=previous_count,
                                            conflicting_payload_fingerprint=fingerprint,
                                            conflicting_event_count=len(evs),
                                            action="quarantined_not_forwarded")
                            continue
                        if classification == "upgrade":
                            self.upgraded_signatures += 1
                            self._telemetry(name, "signature_payload_upgraded", signature=sig,
                                            payload_fingerprint=fingerprint, event_count=len(evs))
                        else:
                            self.signatures += 1
                        context_slot = (res.get("context") or {}).get("slot")
                        if isinstance(context_slot, int) and not isinstance(context_slot, bool) and context_slot > 0:
                            self.last_slot[name] = max(context_slot, self.last_slot.get(name, 0))
                        if evs:
                            self.decoded_events += len(evs)
                        # Wake confirmed-block recovery even if processed logs do not decode.
                        if self.include_source_metadata:
                            self.on_events(evs, sig, context_slot, recv, name)
                        elif evs:
                            self.on_events(evs, sig, context_slot, recv)
                        if evs:
                            self._telemetry(name, "decoded", signature=sig, slot=context_slot, event_count=len(evs))
                        else:
                            self._telemetry(name, "signature_no_decoded_events", signature=sig, slot=context_slot)
                    self.disconnects[name] = self.disconnects.get(name, 0) + 1
                    self._disconnected_at[name] = time.time()
                    if session_started and time.time() - session_started >= 60:
                        backoff = 1
                    self._telemetry(name, "disconnected", error_type="WebSocketClosed", retry_seconds=backoff,
                                    disconnect_count=self.disconnects[name])
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.disconnects[name] = self.disconnects.get(name, 0) + 1
                self._disconnected_at[name] = time.time()
                if session_started and time.time() - session_started >= 60:
                    backoff = 1
                self._telemetry(name, "disconnected", error_type=type(e).__name__, retry_seconds=backoff,
                                disconnect_count=self.disconnects[name])
                self.log(f"feed {name} dropped: {type(e).__name__}; reconnect in {backoff}s")
            # Backoff is reset only after a genuinely stable session. Short-lived
            # connections otherwise escalate instead of hammering a flapping endpoint.
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)

    async def run(self):
        await asyncio.gather(*(self._one(u) for u in self.urls))
