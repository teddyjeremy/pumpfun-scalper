"""Preflight every configured Solana WebSocket endpoint before paper observation."""
from __future__ import annotations

import argparse
import asyncio
import json

import websockets

from pumpbot.config import Config, redact


async def check_endpoint(url: str, timeout: float) -> None:
    """Connect, issue logsSubscribe, and require a successful JSON-RPC ack."""
    async with websockets.connect(
        url, open_timeout=timeout, close_timeout=5, ping_interval=20, ping_timeout=10,
        max_size=2 ** 20,
    ) as ws:
        await ws.send(json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "logsSubscribe",
            "params": [{"mentions": ["6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"]},
                       {"commitment": "processed"}],
        }))
        while True:
            message = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
            if message.get("id") != 1:
                continue
            if message.get("error"):
                raise RuntimeError(f"logsSubscribe rejected: {message['error']}")
            if message.get("result") is None:
                raise RuntimeError(f"Unexpected subscription acknowledgement: {message}")
            return


async def main(timeout: float) -> None:
    config = Config.from_env()
    if not config.feed_ws_urls:
        raise SystemExit("No FEED_WS_URLS endpoints configured")
    failures = []
    for index, url in enumerate(config.feed_ws_urls, start=1):
        label = redact(url)
        try:
            await check_endpoint(url, timeout)
            print(f"PASS feed endpoint {index}/{len(config.feed_ws_urls)}: {label} (logsSubscribe accepted)")
        except Exception as exc:
            failures.append((label, type(exc).__name__, str(exc)))
            print(f"FAIL feed endpoint {index}/{len(config.feed_ws_urls)}: {label}: {type(exc).__name__}: {exc}")
    if failures:
        raise SystemExit(f"{len(failures)} of {len(config.feed_ws_urls)} feed endpoint preflight checks failed")
    print(f"All {len(config.feed_ws_urls)} configured feed endpoint(s) passed preflight.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=15.0)
    args = parser.parse_args()
    asyncio.run(main(args.timeout))
