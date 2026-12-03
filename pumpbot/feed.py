"""Websocket feed: logsSubscribe(mentions=[pump program]) on every FEED_WS_URLS endpoint at once, de-duplicated.

Running 2+ endpoints is the cheapest way to cut lag and survive one provider dropping. URLs may contain API keys;
they are only ever logged redacted.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from collections import OrderedDict
from urllib.parse import urlsplit

import websockets

from .config import redact
from .events import events_from_logs, events_from_transaction

PUMP_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"


class Feed:
    def __init__(self, urls: list[str], on_events, log=print, on_telemetry=None,
                 include_source_metadata=False, on_reconnect=None,
                 enhanced_transactions: bool | None = None):
        self.urls, self.on_events, self.log = urls, on_events, log
        self.on_telemetry = on_telemetry
        self.include_source_metadata = include_source_metadata
        self.on_reconnect = on_reconnect
        self.enhanced_transactions = (
            os.getenv("HELIUS_ENHANCED_TRANSACTION_SUBSCRIBE", "true").lower()
            not in {"0", "false", "no", "off"}
            if enhanced_transactions is None else bool(enhanced_transactions)
        )
        self.enhanced_subscriptions: dict[str, int] = {}
        self.enhanced_subscription_errors: dict[str, int] = {}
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
                "notifications": self.notification_count, "last_message_epoch": dict(self.last_msg),
                "enhanced_transaction_subscriptions": dict(self.enhanced_subscriptions),
                "enhanced_transaction_subscription_errors": dict(self.enhanced_subscription_errors)}

    @staticmethod
    def _payload_fingerprint(events: list[tuple[str, dict]]) -> str:
        # Fingerprint decoded Pump events, not provider-specific raw log lines.
        # Irrelevant program logs can differ while the trade payload is identical.
        payload = json.dumps(events or [], ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _classify_signature(self, sig: str, fingerprint: str, event_count: int = 0,
                            source: str = "logs") -> str:
        """Prefer complete transaction/CPI payloads over possibly truncated log payloads."""
        previous = self.seen.get(sig)
        if previous is not None:
            self.seen.move_to_end(sig)
            if isinstance(previous, tuple):
                previous_fingerprint, previous_count = previous[:2]
                previous_source = previous[2] if len(previous) > 2 else "logs"
            else:
                previous_fingerprint, previous_count, previous_source = previous, 0, "logs"
            if previous_fingerprint == fingerprint:
                return "duplicate"
            if previous_count == 0 and event_count > 0:
                self.seen[sig] = (fingerprint, event_count, source)
                return "upgrade"
            if previous_source == "logs" and source == "transaction" and event_count > 0:
                self.seen[sig] = (fingerprint, event_count, source)
                return "upgrade"
            if previous_source == "transaction" and source == "logs":
                return "superseded"
            return "conflict"
        self.seen[sig] = (fingerprint, event_count, source)
        if len(self.seen) > 200_000:
            for _ in range(20_000):
                self.seen.popitem(last=False)
        return "new"

    @staticmethod
    def _is_helius_endpoint(url: str) -> bool:
        host = (urlsplit(url).hostname or "").lower()
        return host == "helius-rpc.com" or host.endswith(".helius-rpc.com") or "helius" in host

    @staticmethod
    def _decode_notification(message: dict):
        """Return (signature, slot, events, source) for either Helius or standard WS."""
        method = message.get("method")
        params = message.get("params") or {}
        result = params.get("result") or {}
        if method == "transactionNotification":
            signature = result.get("signature")
            slot = result.get("slot")
            transaction = result.get("transaction") or {}
            meta = transaction.get("meta") or {}
            if meta.get("err") is not None:
                return signature, slot, [], "transaction"
            return signature, slot, events_from_transaction(transaction), "transaction"
        value = result.get("value") or {}
        if value.get("err") is not None:
            return None, None, [], "logs"
        context = result.get("context") or {}
        return value.get("signature"), context.get("slot"), events_from_logs(value.get("logs") or []), "logs"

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
                    enhanced_requested = self.enhanced_transactions and self._is_helius_endpoint(url)
                    if enhanced_requested:
                        await ws.send(json.dumps({
                            "jsonrpc": "2.0", "id": 2, "method": "transactionSubscribe",
                            "params": [
                                {"accountInclude": [PUMP_PROGRAM], "vote": False, "failed": False},
                                {"commitment": "processed", "encoding": "jsonParsed",
                                 "transactionDetails": "full", "showRewards": False,
                                 "maxSupportedTransactionVersion": 1},
                            ],
                        }))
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
                        if m.get("id") == 2:
                            if m.get("error"):
                                self.enhanced_subscription_errors[name] = self.enhanced_subscription_errors.get(name, 0) + 1
                                self._telemetry(name, "enhanced_transaction_subscribe_unavailable",
                                                error=m.get("error"), fallback="logsSubscribe")
                            else:
                                self.enhanced_subscriptions[name] = self.enhanced_subscriptions.get(name, 0) + 1
                                self._telemetry(name, "enhanced_transaction_subscribed",
                                                subscription_id=m.get("result"))
                            continue
                        if m.get("id") == 1:
                            self._telemetry(name, "logs_subscribed", subscription_id=m.get("result"))
                            continue
                        sig, context_slot, evs, source = self._decode_notification(m)
                        if not sig:
                            continue
                        self.notification_count += 1
                        fingerprint = self._payload_fingerprint(evs)
                        classification = self._classify_signature(sig, fingerprint, len(evs), source)
                        if classification in {"duplicate", "superseded"}:
                            self.duplicates += 1
                            self._telemetry(name,
                                            "lower_priority_notification_ignored" if classification == "superseded" else "duplicate_signature",
                                            signature=sig, payload_fingerprint=fingerprint, source=source)
                            continue
                        if classification == "conflict":
                            self.conflicting_duplicate_signatures += 1
                            previous = self.seen.get(sig)
                            previous_fingerprint, previous_count = previous[:2] if isinstance(previous, tuple) else (previous, 0)
                            previous_source = previous[2] if isinstance(previous, tuple) and len(previous) > 2 else "logs"
                            self._telemetry(name, "conflicting_duplicate_signature", signature=sig,
                                            first_payload_fingerprint=previous_fingerprint,
                                            first_event_count=previous_count, first_source=previous_source,
                                            conflicting_payload_fingerprint=fingerprint,
                                            conflicting_event_count=len(evs), conflicting_source=source,
                                            action="quarantined_not_forwarded")
                            continue
                        if classification == "upgrade":
                            self.upgraded_signatures += 1
                            self._telemetry(name, "signature_payload_upgraded", signature=sig,
                                            payload_fingerprint=fingerprint, event_count=len(evs))
                        else:
                            self.signatures += 1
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
                            self._telemetry(name, "decoded", signature=sig, slot=context_slot,
                                            event_count=len(evs), source=source)
                        else:
                            self._telemetry(name, "signature_no_decoded_events", signature=sig,
                                            slot=context_slot, source=source)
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
