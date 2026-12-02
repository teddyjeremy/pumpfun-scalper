#!/usr/bin/env python3
"""Causal four-lane replay using websocket-observed receive times.

Unlike sniper_four_lane_replay.py, which replays only transactions that made it
through confirmed-block recovery, this diagnostic replays every transaction for
which the original processed websocket notification was recorded and whose
source-feed age was within the configured freshness bound. Canonical event
payloads supply reserves and wallet attribution; websocket receive timestamps
supply the decision-availability clock.

This is an offline counterfactual diagnostic. It does not change production
dispatch, bypass confirmation, sign transactions, or submit anything.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from typing import Any

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from pumpbot.four_lane_adapters import make_default_adapters
from pumpbot.four_lane_paper_observer import FourLanePaperObserver
from pumpbot.live_exec_sim import VirtualWallet


def read_jsonl(path: str) -> list[dict]:
    rows: list[dict] = []
    if not os.path.isfile(path):
        return rows
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


def replay(
    data_dir: str,
    out_dir: str,
    *,
    stake_usd: float = 1.0,
    starting_wallet_usd: float = 10.0,
    gas_usd: float = 0.0285,
    max_feed_age_seconds: float = 3.0,
    entry_delay_ms: int = 300,
    take_profit: float = 0.20,
    stop_loss: float = 0.12,
    max_hold_ms: int = 30_000,
) -> dict[str, Any]:
    with open(os.path.join(data_dir, "sol_usd_snapshot.json"), encoding="utf-8") as handle:
        sol_usd = float(json.load(handle)["sol_usd"])
    if not (sol_usd > 0 and stake_usd > 0 and starting_wallet_usd > 0 and gas_usd >= 0):
        raise ValueError("invalid SOL/USD, stake, wallet or gas assumption")
    if max_feed_age_seconds <= 0 or entry_delay_ms < 1 or max_hold_ms < 1:
        raise ValueError("freshness, entry delay and max hold must be positive")

    summaries_by_signature: dict[str, list[dict]] = defaultdict(list)
    for row in read_jsonl(os.path.join(data_dir, "sniper_transactions_sniper.jsonl")):
        signature = row.get("signature")
        if signature:
            summaries_by_signature[str(signature)].append(row)

    events_by_signature: dict[str, list[tuple[int, str, dict]]] = defaultdict(list)
    for row in read_jsonl(os.path.join(data_dir, "sniper_canonical_events_sniper.jsonl")):
        signature = row.get("signature")
        payload = row.get("payload")
        if signature and isinstance(payload, dict):
            events_by_signature[str(signature)].append((
                int(row.get("event_index") or 0),
                str(row.get("event_type") or ""),
                payload,
            ))

    candidates = []
    skipped: dict[str, int] = defaultdict(int)
    feed_ages = []
    for signature, rows in summaries_by_signature.items():
        ages = [r.get("feed_latency_seconds") for r in rows]
        received = [r.get("feed_received_at_epoch") for r in rows]
        if any(not isinstance(x, (int, float)) for x in ages + received):
            skipped["missing_processed_feed_timestamp"] += 1
            continue
        age = max(float(x) for x in ages)
        if age < -2.0 or age > max_feed_age_seconds:
            skipped["stale_or_future_processed_feed"] += 1
            continue
        received_at = max(float(x) for x in received)
        slots = {int(r.get("slot") or 0) for r in rows}
        if len(slots) != 1 or next(iter(slots)) <= 0:
            skipped["invalid_or_conflicting_slot"] += 1
            continue
        slot = next(iter(slots))
        raw_events = events_by_signature.get(signature, [])
        if not raw_events:
            skipped["missing_canonical_event_payload"] += 1
            continue
        candidates.append({
            "signature": signature,
            "rows": rows,
            "received_at": received_at,
            "received_ms": int(received_at * 1000),
            "slot": slot,
            "events": [(kind, payload) for _, kind, payload in sorted(raw_events)],
            "max_feed_age_seconds": age,
            "observation_sequence": min(int(r.get("observation_sequence") or 0) for r in rows),
        })

    # Preserve actual websocket arrival order. Never sort old notifications
    # into canonical slot order because that would introduce look-ahead.
    candidates.sort(key=lambda x: (x["received_ms"], x["observation_sequence"], x["signature"]))

    stake_sol = stake_usd / sol_usd
    wallet_sol = starting_wallet_usd / sol_usd
    gas_sol = (gas_usd / 2.0) / sol_usd
    adapters = make_default_adapters(
        stake=stake_sol,
        delay_ms=entry_delay_ms,
        take_profit=take_profit,
        stop_loss=stop_loss,
        max_hold_ms=max_hold_ms,
        min_buyers=2,
        gas_quote=gas_sol,
        lane_a_max_hold_ms=min(max_hold_ms, 10_000),
    )
    wallets = {
        lane: VirtualWallet(lane, wallet_sol, gas_quote=gas_sol)
        for lane in "ABCD"
    }
    observer = FourLanePaperObserver(adapters, wallets, entry_window_seconds=30)
    replayed = 0
    submitted = 0
    rejected = 0
    previous_received_ms = -1
    previous_slot = 0

    for item in candidates:
        if item["received_ms"] < previous_received_ms:
            skipped["non_monotonic_receive_time"] += 1
            continue
        if item["slot"] < previous_slot:
            skipped["out_of_order_processed_notification"] += 1
            continue
        fee_by_mint = {}
        for kind, payload in item["events"]:
            if kind == "trade" and payload.get("mint"):
                fee_by_mint[str(payload["mint"])] = {
                    "fee_bps": payload.get("fee_bps", 0),
                    "creator_fee_bps": payload.get("creator_fee_bps", 0),
                }
        summaries = [
            {
                **row,
                "received_ms": item["received_ms"],
                "slot": item["slot"],
                **fee_by_mint.get(str(row.get("mint")), {}),
            }
            for row in item["rows"]
        ]
        observer.timer_tick(item["received_ms"])
        try:
            result = observer.process_transaction(
                summaries,
                item["events"],
                item["signature"],
                item["slot"],
                item["received_ms"],
            )
        except ValueError as exc:
            skipped["observer_rejected_input"] += 1
            continue
        previous_received_ms = item["received_ms"]
        previous_slot = item["slot"]
        if result.get("execution", {}).get("status") != "applied":
            skipped["observer_non_applied"] += 1
            continue
        replayed += 1
        submitted += len(result.get("submitted") or [])
        rejected += len(result.get("rejected") or [])
        feed_ages.append(item["max_feed_age_seconds"])

    lanes = {}
    for lane, wallet in wallets.items():
        state = wallet.snapshot()
        sell_fills = [fill for fill in state.get("fills", []) if fill.get("side") == "sell"]
        pnl_sol = [float(fill.get("pnl_quote") or 0.0) for fill in sell_fills]
        wins = sum(value > 0 for value in pnl_sol)
        lanes[lane] = {
            "starting_wallet_usd": starting_wallet_usd,
            "ending_wallet_usd": round(float(state["balance"]) * sol_usd, 8),
            "realized_net_pnl_usd": round(float(state["realized"]) * sol_usd, 8),
            "closed_trades": len(sell_fills),
            "wins": wins,
            "losses": len(sell_fills) - wins,
            "win_rate": round(wins / len(sell_fills), 6) if sell_fills else None,
            "buy_orders": sum(1 for order in state.get("orders", []) if order.get("side") == "buy"),
            "sell_orders": sum(1 for order in state.get("orders", []) if order.get("side") == "sell"),
            "expired_orders": sum(1 for order in state.get("orders", []) if order.get("status") == "expired"),
            "open_position": state.get("position"),
            "pending_order": state.get("pending"),
            "fills": state.get("fills", []),
            "orders": state.get("orders", []),
        }

    result = {
        "schema_version": 1,
        "paper_only": True,
        "replay_model": "causal four-lane replay over source-feed-fresh websocket-observed transactions",
        "signal_clock": "original processed websocket receive timestamp",
        "event_payload_source": "canonical confirmed-block event artifact, joined by signature",
        "sol_usd": sol_usd,
        "stake_usd": stake_usd,
        "starting_wallet_usd_per_lane": starting_wallet_usd,
        "gas_usd_round_trip": gas_usd,
        "max_feed_age_seconds": max_feed_age_seconds,
        "entry_delay_ms": entry_delay_ms,
        "take_profit": take_profit,
        "stop_loss": stop_loss,
        "max_hold_ms": max_hold_ms,
        "candidate_transactions": len(candidates),
        "replayed_transactions": replayed,
        "submitted_intents": submitted,
        "rejected_intents": rejected,
        "median_source_feed_age_seconds": (
            sorted(feed_ages)[len(feed_ages) // 2] if feed_ages else None
        ),
        "skipped": dict(skipped),
        "lanes": lanes,
        "limitations": [
            "Offline counterfactual only; production dispatch remains confirmed-block ordered.",
            "Canonical event payloads are paired with original websocket receive timestamps; this estimates processed-feed decision availability but is not a persisted live processed-feed fill stream.",
            "Transactions missing an original websocket receive timestamp or exceeding the freshness limit are excluded, never backdated.",
            "Out-of-order lower-slot notifications are skipped rather than reordered into the past.",
            "Virtual reserve fills do not model leader inclusion, priority-fee bidding, RPC submission failures or guaranteed execution.",
            "A positive result is a research candidate only and requires independent-session and exact curve-quote validation.",
        ],
    }
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "four_lane_processed_feed_replay.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(json.dumps({k: v for k, v in result.items() if k != "lanes"}, indent=2))
    for lane, metrics in lanes.items():
        print(
            f'{lane}: closed={metrics["closed_trades"]} '
            f'W/L={metrics["wins"]}/{metrics["losses"]} '
            f'net=${metrics["realized_net_pnl_usd"]:.6f}'
        )
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="./data")
    parser.add_argument("--out", default="./report")
    parser.add_argument("--stake-usd", type=float, default=1.0)
    parser.add_argument("--starting-wallet-usd", type=float, default=10.0)
    parser.add_argument("--gas-usd", type=float, default=0.0285)
    parser.add_argument("--max-feed-age-seconds", type=float, default=3.0)
    parser.add_argument("--entry-delay-ms", type=int, default=300)
    parser.add_argument("--take-profit", type=float, default=0.20)
    parser.add_argument("--stop-loss", type=float, default=0.12)
    parser.add_argument("--max-hold-ms", type=int, default=30_000)
    args = parser.parse_args()
    replay(
        args.data_dir,
        args.out,
        stake_usd=args.stake_usd,
        starting_wallet_usd=args.starting_wallet_usd,
        gas_usd=args.gas_usd,
        max_feed_age_seconds=args.max_feed_age_seconds,
        entry_delay_ms=args.entry_delay_ms,
        take_profit=args.take_profit,
        stop_loss=args.stop_loss,
        max_hold_ms=args.max_hold_ms,
    )


if __name__ == "__main__":
    main()
