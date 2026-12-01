
import asyncio
import json

import pytest

from pumpbot.feed import Feed


class _FakeWebSocket:
    def __init__(self, message):
        self.message = message
        self.sent = []

    async def send(self, value):
        self.sent.append(value)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.message is None:
            raise asyncio.CancelledError
        message, self.message = self.message, None
        return message


class _FakeContext:
    def __init__(self, websocket):
        self.websocket = websocket

    async def __aenter__(self):
        return self.websocket

    async def __aexit__(self, *args):
        return False


def test_feed_wakes_confirmed_recovery_for_undecodable_processed_notification(monkeypatch):
    raw = json.dumps({
        "params": {"result": {
            "context": {"slot": 321},
            "value": {
                "signature": "cpi-only-signature",
                "err": None,
                "logs": ["Program log: truncated before event"],
            },
        }}
    })
    ws = _FakeWebSocket(raw)
    monkeypatch.setattr("pumpbot.feed.websockets.connect", lambda *args, **kwargs: _FakeContext(ws))
    calls = []
    feed = Feed(
        ["wss://example.invalid"],
        lambda *args: calls.append(args),
        include_source_metadata=True,
    )

    async def run_once():
        with pytest.raises(asyncio.CancelledError):
            await feed._one("wss://example.invalid")

    asyncio.run(run_once())
    assert len(calls) == 1
    assert calls[0][0] == []
    assert calls[0][1:3] == ("cpi-only-signature", 321)


def test_feed_reconnect_reports_last_observed_slot(monkeypatch):
    import time

    raw = json.dumps({
        "params": {"result": {
            "context": {"slot": 322},
            "value": {"signature": "resume-signature", "err": None, "logs": []},
        }}
    })
    ws = _FakeWebSocket(raw)
    monkeypatch.setattr("pumpbot.feed.websockets.connect", lambda *args, **kwargs: _FakeContext(ws))
    reconnects = []
    feed = Feed(
        ["wss://example.invalid"],
        lambda *args: None,
        include_source_metadata=True,
        on_reconnect=lambda endpoint, slot: reconnects.append((endpoint, slot)),
    )
    endpoint = "wss://example.invalid"
    feed.last_slot[endpoint] = 321
    feed._disconnected_at[endpoint] = time.time() - 2

    async def run_once():
        with pytest.raises(asyncio.CancelledError):
            await feed._one(endpoint)

    asyncio.run(run_once())
    assert reconnects == [(endpoint, 321)]
    assert feed.last_slot[endpoint] == 322
