#!/usr/bin/env python3
"""Replay exact processed-websocket transactions actually applied by the observer.

The processed-event journal preserves payloads and decision timestamps; the dispatch
journal proves the observer applied each transaction. Both are required for this
production-path replay. Virtual reserve fills remain reference fills, not chain fills.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from types import SimpleNamespace
from typing import Any

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from pumpbot.four_lane_adapters import make_default_adapters
from pumpbot.four_lane_paper_observer import FourLanePaperObserver
from pumpbot.live_exec_sim import VirtualWallet
from pumpbot.transaction_intel import build_transaction_summaries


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


def signal_diagnostics(candidates: list[dict], entry_window_seconds: int = 30) -> dict[str, Any]:
    rows = []
    for item in candidates:
        for summary in item["rows"]:
            try:
                t_plus = float(summary.get("t_plus"))
            except (TypeError, ValueError):
                continue
            if 0 <= t_plus <= entry_window_seconds:
                rows.append({
                    **summary,
                    "_received_ms": item["received_ms"],
                    "_slot": item["slot"],
                })
    rows.sort(key=lambda row: (
        row["_received_ms"],
        int(row.get("observation_sequence") or 0),
        row["_slot"],
    ))

    multi_buyer = [row for row in rows if int(row.get("buyer_count") or 0) >= 2]
    buy_size = [row for row in multi_buyer if float(row.get("buy_sol") or 0.0) >= 0.5]
    positive_flow = [row for row in buy_size if float(row.get("net_buy_sol") or 0.0) > 0]
    creator_clear = [row for row in positive_flow if not bool(row.get("creator_sell"))]

    pending: dict[str, dict] = {}
    lane_c = defaultdict(int)
    for row in rows:
        mint = str(row.get("mint") or "")
        if not mint:
            continue
        now_ms = int(row["_received_ms"])
        slot = int(row["_slot"])
        state = pending.get(mint)
        # Match the observer timer: expire a probe before evaluating this event.
        if state and now_ms - state["signal_ms"] > 3000:
            pending.pop(mint, None)
            lane_c["expired_before_confirmation"] += 1
            state = None
        if state:
            if slot <= state["signal_slot"]:
                lane_c["same_or_older_slot"] += 1
                continue
            reasons = []
            if int(row.get("buyer_count") or 0) < 2:
                reasons.append("confirmation_buyers_below_two")
            if float(row.get("buy_sol") or 0.0) < 0.5:
                reasons.append("confirmation_buy_below_0_5_sol")
            if float(row.get("net_buy_sol") or 0.0) <= 0:
                reasons.append("confirmation_net_flow_nonpositive")
            if bool(row.get("creator_sell")):
                reasons.append("confirmation_creator_sell")
            signal_price = float(state.get("signal_price") or 0.0)
            current_price = float(row.get("final_price_sol") or 0.0)
            move = current_price / signal_price - 1.0 if signal_price > 0 and current_price > 0 else None
            if move is None or move < 0.05:
                reasons.append("confirmation_move_below_five_percent")
            if not reasons:
                lane_c["confirmed"] += 1
                pending.pop(mint, None)
            else:
                for reason in reasons:
                    lane_c[reason] += 1
            continue
        if (
            int(row.get("buyer_count") or 0) >= 1
            and float(row.get("buy_sol") or 0.0) >= 0.5
            and float(row.get("net_buy_sol") or 0.0) > 0
            and not bool(row.get("creator_sell"))
        ):
            pending[mint] = {
                "signal_ms": now_ms,
                "signal_slot": slot,
                "signal_price": row.get("final_price_sol"),
            }
            lane_c["seed_candidates"] += 1

    # Raw Lane A rolling signals before its one-position and per-mint cooldown locks.
    history: dict[str, list[dict]] = defaultdict(list)
    lane_a_signals = 0
    for row in rows:
        mint = str(row.get("mint") or "")
        now_ms = int(row["_received_ms"])
        history[mint] = [item for item in history[mint] if now_ms - item["received_ms"] <= 1000]
        history[mint].append({
            "received_ms": now_ms,
            "buyers": set(row.get("buyer_wallets") or []),
            "buy": float(row.get("buy_sol") or 0.0),
            "sell": float(row.get("sell_sol") or 0.0),
            "net": float(row.get("net_buy_sol") or 0.0),
            "creator_buy": bool(row.get("creator_buy")),
            "creator_sell": bool(row.get("creator_sell")),
            "first": float(row.get("first_event_price_sol") or row.get("final_price_sol") or 0.0),
            "price": float(row.get("final_price_sol") or 0.0),
        })
        window = history[mint]
        buyers = set().union(*(item["buyers"] for item in window))
        gross = sum(item["buy"] for item in window)
        net = sum(item["net"] for item in window)
        sells = sum(item["sell"] for item in window)
        first_price = next((item["first"] for item in window if item["first"] > 0), 0.0)
        current_price = float(row.get("final_price_sol") or 0.0)
        move = current_price / first_price - 1.0 if first_price and current_price else None
        sell_ratio = sells / gross if gross else float("inf")
        if (
            len(window) >= 2 and len(buyers) >= 2 and gross >= 0.10 and net >= 0.10
            and not any(item["creator_buy"] or item["creator_sell"] for item in window)
            and sell_ratio <= 0.25 and move is not None and 0.08 <= move <= 0.15
        ):
            lane_a_signals += 1

    return {
        "launch_window_seconds": entry_window_seconds,
        "fresh_launch_window_summaries": len(rows),
        "distinct_launch_mints": len({str(row.get("mint")) for row in rows}),
        "lane_a_raw_rolling_signals_before_portfolio_and_cooldown": lane_a_signals,
        "lane_b_same_transaction_gates": {
            "summaries": len(rows),
            "multi_buyer": len(multi_buyer),
            "multi_buyer_buy_at_least_0_5_sol": len(buy_size),
            "positive_net_flow": len(positive_flow),
            "creator_sell_clear": len(creator_clear),
            "fully_eligible": len(creator_clear),
        },
        "lane_d_same_transaction_gates": {
            "summaries": len(rows),
            "multi_buyer": len(multi_buyer),
            "multi_buyer_buy_at_least_0_5_sol": len(buy_size),
            "positive_net_flow": len(positive_flow),
            "creator_sell_clear": len(creator_clear),
            "fully_eligible_before_wallet_locks": len(creator_clear),
        },
        "lane_c_seed_confirmation": {
            "seed_buyers_minimum": 1,
            "seed_buy_sol_minimum": 0.5,
            "confirmation_buyers_minimum": 2,
            "confirmation_buy_sol_minimum": 0.5,
            "confirmation_move_minimum": 0.05,
            "confirmation_window_ms": 3000,
            **dict(lane_c),
            "pending_at_end": len(pending),
        },
    }


def load_processed_event_candidates(
    data_dir: str,
    max_feed_age_seconds: float,
) -> tuple[list[dict], dict[str, int], list[float]]:
    """Rebuild candidates from the exact event payloads used by the production fast path."""
    event_path = os.path.join(data_dir, "sniper_processed_events_sniper.jsonl")
    event_rows = read_jsonl(event_path)

    dispatch_path = os.path.join(data_dir, "sniper_four_lane_dispatch_sniper.jsonl")
    dispatch_rows = read_jsonl(dispatch_path)
    if not dispatch_rows:
        raise FileNotFoundError(
            "Processed-feed replay requires the four-lane dispatch journal to prove "
            "which processed notifications were actually applied."
        )
    applied_dispatches = {
        str(row.get("signature")): row
        for row in dispatch_rows
        if row.get("source_mode") == "processed_websocket"
        and row.get("execution_status") == "applied"
        and row.get("signature")
    }
    event_signatures = {str(row.get("signature")) for row in event_rows if row.get("signature")}
    if not event_rows and not applied_dispatches:
        return [], {}, []
    missing_events = sorted(set(applied_dispatches) - event_signatures)
    if missing_events:
        raise ValueError(
            f"{len(missing_events)} applied processed-websocket dispatches have no "
            "matching exact processed-event journal row; refusing incomplete replay."
        )

    launches = {}
    for row in read_jsonl(os.path.join(data_dir, "sniper_launches_sniper.jsonl")):
        mint = row.get("mint")
        if not mint:
            continue
        launches[str(mint)] = SimpleNamespace(
            mint=str(mint),
            created_at=int(row.get("created_at") or 0),
            creator=row.get("creator"),
            symbol=row.get("symbol") or str(mint)[:8],
            name=row.get("name") or "",
            create_signature=row.get("create_signature") or "",
            quote_mint=row.get("quote_mint") or "SOL",
            is_mayhem_mode=bool(row.get("is_mayhem_mode")),
            is_cashback_enabled=bool(row.get("is_cashback_enabled")),
        )

    candidates = []
    skipped: dict[str, int] = defaultdict(int)
    feed_ages = []
    seen_signatures = set()
    for sequence, row in enumerate(event_rows):
        signature = str(row.get("signature") or "")
        dispatch = applied_dispatches.get(signature)
        if dispatch is None:
            skipped["processed_event_not_applied_by_observer"] += 1
            continue
        slot = int(row.get("slot") or 0)
        source_received_at = row.get("source_received_at_epoch")
        journal_decision_ms = int(row.get("decision_received_ms") or 0)
        dispatch_decision_ms = int(dispatch.get("dispatch_received_ms") or 0)
        if not journal_decision_ms or journal_decision_ms != dispatch_decision_ms:
            raise ValueError(
                f"Processed-event and applied-dispatch decision clocks disagree for {signature}; "
                "refusing a non-identical replay."
            )
        decision_received_ms = dispatch_decision_ms
        source_age = row.get("source_feed_age_seconds")
        processing_age = row.get("processing_feed_age_seconds")
        if not signature or not slot or not decision_received_ms:
            skipped["invalid_processed_event_record"] += 1
            continue
        if signature in seen_signatures:
            skipped["duplicate_processed_event_signature"] += 1
            continue
        seen_signatures.add(signature)
        if not isinstance(source_received_at, (int, float)):
            skipped["missing_source_receive_timestamp"] += 1
            continue
        if source_age is not None and (
            not isinstance(source_age, (int, float))
            or not -2.0 <= float(source_age) <= max_feed_age_seconds
        ):
            skipped["stale_source_feed_event"] += 1
            continue
        if processing_age is not None and (
            not isinstance(processing_age, (int, float))
            or not -2.0 <= float(processing_age) <= max_feed_age_seconds
        ):
            skipped["stale_processing_feed_event"] += 1
            continue

        eligible_mints = set(str(mint) for mint in row.get("eligible_mints", []))
        eligible_launches = {
            mint: launch for mint, launch in launches.items()
            if mint in eligible_mints
        }
        events = []
        for item in row.get("events") or []:
            if not isinstance(item, dict) or not isinstance(item.get("event"), dict):
                continue
            kind = str(item.get("kind") or "")
            if kind:
                events.append((kind, item["event"]))
        summaries = build_transaction_summaries(events, eligible_launches, signature, slot)
        expected_summaries = int(dispatch.get("summaries_processed") or 0)
        if len(summaries) != expected_summaries:
            raise ValueError(
                f"Reconstructed {len(summaries)} summaries for {signature}, but the observer "
                f"recorded {expected_summaries}; refusing a non-identical replay."
            )
        observer_sequence = int(dispatch.get("observer_sequence") or sequence)
        received_ms = decision_received_ms
        for summary in summaries:
            summary["received_ms"] = received_ms
            summary["slot"] = slot
            summary["feed_latency_seconds"] = source_age
            summary["feed_received_at_epoch"] = float(source_received_at)
            summary["observation_sequence"] = observer_sequence
        age_for_metrics = float(source_age) if isinstance(source_age, (int, float)) else 0.0
        if source_age is not None:
            feed_ages.append(age_for_metrics)
        candidates.append({
            "signature": signature,
            "rows": summaries,
            "received_at": received_ms / 1000.0,
            "received_ms": received_ms,
            "source_received_at": float(source_received_at),
            "source_received_ms": int(row.get("source_received_ms") or source_received_at * 1000),
            "slot": slot,
            "events": events,
            "max_feed_age_seconds": age_for_metrics,
            "processing_feed_age_seconds": processing_age,
            "observation_sequence": int(dispatch.get("observer_sequence") or sequence),
        })
    candidates.sort(key=lambda item: (
        item["received_ms"], item["observation_sequence"], item["signature"]
    ))
    return candidates, dict(skipped), feed_ages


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
    allow_recovery_fallback: bool = False,
) -> dict[str, Any]:
    with open(os.path.join(data_dir, "sol_usd_snapshot.json"), encoding="utf-8") as handle:
        sol_usd = float(json.load(handle)["sol_usd"])
    if not (sol_usd > 0 and stake_usd > 0 and starting_wallet_usd > 0 and gas_usd >= 0):
        raise ValueError("invalid SOL/USD, stake, wallet or gas assumption")
    if max_feed_age_seconds <= 0 or entry_delay_ms < 1 or max_hold_ms < 1:
        raise ValueError("freshness, entry delay and max hold must be positive")

    processed_event_path = os.path.join(data_dir, "sniper_processed_events_sniper.jsonl")
    processed_event_rows = read_jsonl(processed_event_path)
    if processed_event_rows:
        candidates, skipped, feed_ages = load_processed_event_candidates(
            data_dir, max_feed_age_seconds
        )
        event_payload_source = "persisted processed websocket event payloads"
        signal_clock = "actual callback processing timestamp"
    else:
        if not allow_recovery_fallback:
            raise FileNotFoundError(
                "Exact production processed-event journal is missing or empty: "
                f"{processed_event_path}. Refusing to substitute confirmed-block recovery "
                "summaries for the processed websocket feed. Re-run the observation with "
                "the current sniper code, or explicitly pass --allow-recovery-fallback "
                "for a separately labelled counterfactual."
            )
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
                "source_received_at": received_at,
                "source_received_ms": int(received_at * 1000),
                "slot": slot,
                "events": [(kind, payload) for _, kind, payload in sorted(raw_events)],
                "max_feed_age_seconds": age,
                "observation_sequence": min(int(r.get("observation_sequence") or 0) for r in rows),
            })
        event_payload_source = "canonical confirmed-block event artifact joined by signature"
        signal_clock = "original processed websocket receive timestamp"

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
        "schema_version": 2,
        "source_run_id": os.environ.get("SNIPER_REPLAY_SOURCE_RUN_ID"),
        "source_artifact_name": os.environ.get("SNIPER_REPLAY_ARTIFACT_NAME"),
        "candidate_summary_rows": sum(len(item.get("rows") or []) for item in candidates),
        "observer_diagnostics": observer.diagnostics,
        "lane_configuration": {
            lane: observer._adapter_snapshot(adapter)
            for lane, adapter in observer.adapters.items()
        },
        "signal_diagnostics": signal_diagnostics(candidates, entry_window_seconds=30),
        "paper_only": True,
        "replay_model": "causal four-lane replay over exact processed-websocket transactions applied by the observer",
        "signal_clock": signal_clock,
        "event_payload_source": event_payload_source,
        "replay_provenance": (
            "production_processed_websocket_journal" if processed_event_rows
            else "recovery_fallback_counterfactual"
        ),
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
            "When the processed-event journal exists, the replay uses the exact payloads and decision timestamps used by the production fast path.",
            "Recovery-fallback counterfactuals are not production processed-feed replays and must not be interpreted as observed strategy performance.",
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
    parser.add_argument(
        "--allow-recovery-fallback", action="store_true",
        help="Explicitly run a separately labelled counterfactual when the exact processed-event journal is absent.",
    )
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
        allow_recovery_fallback=args.allow_recovery_fallback,
    )


if __name__ == "__main__":
    main()
