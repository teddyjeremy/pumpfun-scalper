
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
