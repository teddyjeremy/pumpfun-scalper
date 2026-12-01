#!/usr/bin/env python3
"""One-hour paper-run execution calibration and feed-coverage audit.

Uses observed Pump.fun curve reserves to quote fixed stake sizes. These are
counterfactual curve quotes, not guaranteed fills or confirmed validator inclusion.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from collections import defaultdict
from statistics import median

LAMPORTS_PER_SOL = 1_000_000_000
TOKEN_RAW_PER_TOKEN = 1_000_000
DEFAULT_SOL_USD = float(os.environ.get("SNIPER_SOL_USD", "150.0"))
STAKE_USD_TIERS = (0.25, 0.50, 1.00, 2.00, 5.00)


def read_jsonl(path):
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                rows.append(value)
    return rows


def number(value, default=None):
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def percentile(values, p):
    values = sorted(values)
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    index = (len(values) - 1) * p
    lo, hi = math.floor(index), math.ceil(index)
    return values[lo] + (values[hi] - values[lo]) * (index - lo)


def curve_quote(row, stake_usd, sol_usd=DEFAULT_SOL_USD):
    """Return constant-product buy and immediate sell quote at one reserve mark."""
    q = number(row.get("virtual_sol_reserves_raw"))
    t = number(row.get("virtual_token_reserves_raw"))
    if not q or not t or q <= 0 or t <= 0 or stake_usd <= 0 or sol_usd <= 0:
        return None
    protocol = max(0.0, number(row.get("fee_bps"), 0.0) or 0.0)
    creator = max(0.0, number(row.get("creator_fee_bps"), 0.0) or 0.0)
    fee_rate = (protocol + creator) / 10_000
    if fee_rate >= 1:
        return None
    spot_sol_per_token = (q / LAMPORTS_PER_SOL) / (t / TOKEN_RAW_PER_TOKEN)
    spend_sol = stake_usd / sol_usd
    net_input = spend_sol * LAMPORTS_PER_SOL * (1 - fee_rate)
    token_out_raw = t * net_input / (q + net_input)
    if token_out_raw <= 0:
        return None
    token_out = token_out_raw / TOKEN_RAW_PER_TOKEN
    buy_avg = spend_sol / token_out
    gross_exit_lamports = q * token_out_raw / (t + token_out_raw)
    gross_exit_sol = gross_exit_lamports / LAMPORTS_PER_SOL
    net_exit_sol = gross_exit_sol * (1 - fee_rate)
    return {
        "stake_usd": stake_usd,
        "spot_sol_per_token": spot_sol_per_token,
        "buy_avg_sol_per_token": buy_avg,
        "buy_curve_impact_pct": (buy_avg / spot_sol_per_token - 1) * 100,
        "tokens_out": token_out,
        "immediate_round_trip_loss_pct": (net_exit_sol / spend_sol - 1) * 100,
        "protocol_fee_bps": protocol,
        "creator_fee_bps": creator,
        "reserve_quote_sol": q / LAMPORTS_PER_SOL,
    }


def build_report(launches, tape, transactions, telemetry, sol_usd=DEFAULT_SOL_USD):
    by_mint = defaultdict(list)
    for row in tape:
        mint = row.get("mint")
        if mint:
            by_mint[str(mint)].append(row)

    cohort = []
    for launch in launches:
        mint = str(launch.get("mint") or "")
        if not mint:
            continue
        rows = []
        for row in by_mint.get(mint, []):
            age = number(row.get("t_plus"))
            if age is not None and 0 <= age <= 30:
                rows.append(row)
        ages = [number(r.get("t_plus")) for r in rows if number(r.get("t_plus")) is not None]
        cohort.append({
            "mint": mint,
            "quote_mint": launch.get("quote_mint", "SOL"),
            "first30_events": len(rows),
            "first30_last_event_age_seconds": max(ages) if ages else None,
            "first30_tape_reached_30s": bool(ages and max(ages) >= 30),
            "first30_buy_events": sum(r.get("side") == "buy" for r in rows),
            "first30_sell_events": sum(r.get("side") == "sell" for r in rows),
        })

    latencies = [x for r in transactions
                 if (x := number(r.get("feed_latency_seconds"))) is not None and x >= 0]
    processing_latencies = [x for r in transactions
                            if (x := number(r.get("processing_latency_seconds"))) is not None and x >= 0]
    recovery_queue_delays = [x for r in transactions
                             if (x := number(r.get("recovery_queue_delay_seconds"))) is not None and x >= 0]
    unknown_feed_observations = sum(r.get("feed_received_at_epoch") is None for r in transactions)
    processing_gaps = []
    processing_ordered = sorted((number(r.get("observed_at_epoch")) for r in transactions
                                 if number(r.get("observed_at_epoch")) is not None))
    for a, b in zip(processing_ordered, processing_ordered[1:]):
        if b >= a:
            processing_gaps.append(b - a)
    feed_gaps = []
    feed_ordered = sorted((number(r.get("feed_received_at_epoch")) for r in transactions
                           if number(r.get("feed_received_at_epoch")) is not None))
    for a, b in zip(feed_ordered, feed_ordered[1:]):
        if b >= a:
            feed_gaps.append(b - a)

    marks = []
    for row in tape:
        if row.get("quote_mint", "SOL") != "SOL":
            continue
        if not row.get("virtual_sol_reserves_raw") or not row.get("virtual_token_reserves_raw"):
            continue
        for stake in STAKE_USD_TIERS:
            quote = curve_quote(row, stake, sol_usd)
            if quote:
                marks.append(quote)

    impact_by_stake = {}
    for stake in STAKE_USD_TIERS:
        vals = [r["buy_curve_impact_pct"] for r in marks if r["stake_usd"] == stake]
        rt = [r["immediate_round_trip_loss_pct"] for r in marks if r["stake_usd"] == stake]
        impact_by_stake[str(stake)] = {
            "sample_count": len(vals),
            "median_buy_curve_impact_pct": median(vals) if vals else None,
            "p90_buy_curve_impact_pct": percentile(vals, .90),
            "median_immediate_round_trip_loss_pct": median(rt) if rt else None,
            "p90_immediate_round_trip_loss_pct": percentile(rt, .90),
        }

    feed_counts = defaultdict(int)
    reconnect_gaps = []
    for row in telemetry:
        status = str(row.get("status") or "unknown")
        feed_counts[status] += 1
        if status == "connected" and row.get("gap_seconds") is not None:
            gap = number(row.get("gap_seconds"))
            if gap is not None and gap >= 0:
                reconnect_gaps.append(gap)

    return {
        "schema_version": 1,
        "mode": "paper_only_counterfactual_calibration",
        "sol_usd_assumption": sol_usd,
        "launch_count": len(cohort),
        "first30": {
            "launches_with_any_trade_event": sum(x["first30_events"] > 0 for x in cohort),
            "launches_with_tape_reaching_30s": sum(x["first30_tape_reached_30s"] for x in cohort),
            "launches_without_observed_trade_to_30s": sum(not x["first30_tape_reached_30s"] for x in cohort),
            "per_launch": cohort,
        },
        "latency": {
            "feed_latency_samples": len(latencies),
            "feed_latency_median_seconds": median(latencies) if latencies else None,
            "feed_latency_p50_seconds": percentile(latencies, .50),
            "feed_latency_p90_seconds": percentile(latencies, .90),
            "feed_latency_p99_seconds": percentile(latencies, .99),
            "processing_latency_samples": len(processing_latencies),
            "processing_latency_p50_seconds": percentile(processing_latencies, .50),
            "processing_latency_p90_seconds": percentile(processing_latencies, .90),
            "processing_latency_p99_seconds": percentile(processing_latencies, .99),
            "recovery_queue_delay_samples": len(recovery_queue_delays),
            "recovery_queue_delay_p50_seconds": percentile(recovery_queue_delays, .50),
            "recovery_queue_delay_p90_seconds": percentile(recovery_queue_delays, .90),
            "unknown_feed_observation_count": unknown_feed_observations,
            "transaction_processing_gap_samples": len(processing_gaps),
            "transaction_processing_gap_p50_seconds": percentile(processing_gaps, .50),
            "transaction_processing_gap_p90_seconds": percentile(processing_gaps, .90),
            "websocket_receive_gap_samples": len(feed_gaps),
            "websocket_receive_gap_p50_seconds": percentile(feed_gaps, .50),
            "websocket_receive_gap_p90_seconds": percentile(feed_gaps, .90),
            "reconnect_count": len(reconnect_gaps),
            "reconnect_gap_total_seconds": sum(reconnect_gaps),
            "reconnect_gap_max_seconds": max(reconnect_gaps) if reconnect_gaps else None,
            "feed_status_counts": dict(feed_counts),
        },
        "curve_execution_calibration": {
            "reserve_mark_count": len({(r.get("mint"), r.get("signature")) for r in tape
                                        if r.get("virtual_sol_reserves_raw") and r.get("virtual_token_reserves_raw")}),
            "stake_tiers_usd": impact_by_stake,
            "interpretation": "Curve impact is reserve-derived for each stake tier. Immediate round-trip loss applies the event's protocol and creator fee rates at unchanged reserves; it excludes latency, intervening trades, gas, priority fees, inclusion probability, partial fills and exit unavailability.",
        },
        "limitations": [
            "A trade observed at or after t+30 is evidence that tape reached that age, not proof of uninterrupted coverage.",
            "No observed trade to t+30 is not evidence of inactivity; consult connection, recovery, queue and slot-coverage telemetry.",
            "Feed latency measures websocket arrival; processing latency measures when confirmed canonical data became actionable. They are different clocks.",
            "Receive-time gaps and feed latency are observed distributions, not validator inclusion latency.",
            "Reserve quotes are counterfactual curve calculations, not guaranteed fills; this report does not model validator priority ordering or partial inclusion.",
            "Wallet co-occurrence does not prove common ownership, funding, coordination or skill.",
        ],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="./data")
    parser.add_argument("--out", default="./report")
    parser.add_argument("--sol-usd", type=float, default=DEFAULT_SOL_USD)
    args = parser.parse_args()
    if args.sol_usd <= 0:
        parser.error("--sol-usd must be positive")
    os.makedirs(args.out, exist_ok=True)
    report = build_report(
        read_jsonl(os.path.join(args.data_dir, "sniper_launches_sniper.jsonl")),
        read_jsonl(os.path.join(args.data_dir, "sniper_tape_sniper.jsonl")),
        read_jsonl(os.path.join(args.data_dir, "sniper_transactions_sniper.jsonl")),
        read_jsonl(os.path.join(args.data_dir, "sniper_feed_telemetry_sniper.jsonl")),
        args.sol_usd,
    )
    snapshot_path = os.path.join(args.data_dir, "sol_usd_snapshot.json")
    if os.path.exists(snapshot_path):
        with open(snapshot_path, encoding="utf-8") as snapshot_file:
            report["sol_usd_snapshot"] = json.load(snapshot_file)
        snapshot_price = number(report["sol_usd_snapshot"].get("sol_usd"))
        if snapshot_price is None or abs(snapshot_price - args.sol_usd) > 1e-6:
            raise SystemExit("SOL/USD snapshot does not match the calibration assumption")
    else:
        report["sol_usd_snapshot"] = {"sol_usd": args.sol_usd, "source": "no live snapshot file"}
    with open(os.path.join(args.out, "sniper_execution_calibration.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, sort_keys=True)
    with open(os.path.join(args.out, "sniper_execution_calibration.md"), "w", encoding="utf-8") as f:
        f.write("# One-hour paper-run execution calibration\n\n")
        f.write(f"- Launches: **{report['launch_count']}**\n")
        f.write(f"- First-30 tape events: **{report['first30']['launches_with_any_trade_event']}** launches\n")
        f.write(f"- Tape observed through t+30s: **{report['first30']['launches_with_tape_reaching_30s']}** launches\n")
        f.write(f"- Websocket feed-latency p50/p90/p99: **{report['latency']['feed_latency_p50_seconds']} / {report['latency']['feed_latency_p90_seconds']} / {report['latency']['feed_latency_p99_seconds']} seconds**\n")
        f.write(f"- Confirmed-data processing-latency p50/p90/p99: **{report['latency']['processing_latency_p50_seconds']} / {report['latency']['processing_latency_p90_seconds']} / {report['latency']['processing_latency_p99_seconds']} seconds**\n")
        f.write(f"- Recovery queue-delay p50/p90: **{report['latency']['recovery_queue_delay_p50_seconds']} / {report['latency']['recovery_queue_delay_p90_seconds']} seconds**\n")
        f.write(f"- Transactions with unknown original websocket receipt: **{report['latency']['unknown_feed_observation_count']}**\n\n")
        f.write("## Stake-size curve impact\n\n| Stake USD | Samples | Median impact | P90 impact | Median immediate round-trip loss |\n|---:|---:|---:|---:|---:|\n")
        for stake, item in report["curve_execution_calibration"]["stake_tiers_usd"].items():
            f.write(f"| {stake} | {item['sample_count']} | {item['median_buy_curve_impact_pct']} | {item['p90_buy_curve_impact_pct']} | {item['median_immediate_round_trip_loss_pct']} |\n")
        f.write("\n## Limitations\n\n" + "".join(f"- {x}\n" for x in report["limitations"]))
    print(json.dumps({
        "launch_count": report["launch_count"],
        "first30": {k: v for k, v in report["first30"].items() if k != "per_launch"},
        "latency": report["latency"],
        "curve_execution_calibration": report["curve_execution_calibration"],
    }, indent=2))


if __name__ == "__main__":
    main()
