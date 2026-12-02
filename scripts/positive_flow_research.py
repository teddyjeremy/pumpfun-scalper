#!/usr/bin/env python3
"""Causal rolling positive-flow strategy research; paper/offline only.

Builds per-mint rolling windows from transaction-complete summaries and replays
identical market data under a threshold grid. No live strategy is changed.
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
from collections import defaultdict

from scripts.paired_latency_replay import read_jsonl, replay_lane, summarize


WINDOWS = (1.0, 2.0)
MIN_BUYERS = (2, 3)
MAX_SELL_RATIOS = (0.25, 0.50)
MIN_NET_BUY_SOL = (0.10, 0.25)
MIN_RESERVE_FRACTIONS = (0.0025, 0.0050)
MAX_PRICE_EXTENSION = 0.15
DELAYS = (0.5, 1.0, 1.5)


def rolling_rows(rows, window_seconds, *, min_buyers, max_sell_ratio,
                 min_net_buy_sol, min_reserve_fraction):
    """Attach causal rolling features using this and prior observed transactions."""
    history = defaultdict(list)
    output = []
    for source in rows:
        tx = dict(source)
        mint = tx.get("mint")
        observed = tx.get("observed_at_epoch")
        if not mint or observed is None:
            output.append(tx)
            continue
        now = float(observed)
        bucket = history[mint]
        bucket.append(tx)
        bucket[:] = [r for r in bucket
                     if now - float(r.get("observed_at_epoch") or now) <= window_seconds
                     and now >= float(r.get("observed_at_epoch") or now)]

        # Some decoded transaction summaries have no buyer_wallets list,
        # while wallet_buy_sol still carries the per-wallet attribution. Use
        # both sources so rolling breadth is not understated.
        buyer_set = set()
        for r in bucket:
            buyer_set.update(str(wallet) for wallet in (r.get("buyer_wallets") or []) if wallet)
            wallet_map = r.get("wallet_buy_sol") or {}
            if isinstance(wallet_map, dict):
                buyer_set.update(
                    str(wallet) for wallet, amount in wallet_map.items()
                    if wallet and float(amount or 0.0) > 0
                )
            first_buyer = r.get("first_buyer_wallet")
            if first_buyer and float(r.get("buy_sol") or 0.0) > 0:
                buyer_set.add(str(first_buyer))
        buyers = sorted(buyer_set)
        buy_sol = sum(float(r.get("buy_sol") or 0.0) for r in bucket)
        sell_sol = sum(float(r.get("sell_sol") or 0.0) for r in bucket)
        net_buy_sol = buy_sol - sell_sol
        sell_ratio = sell_sol / buy_sol if buy_sol > 0 else float("inf")
        creator_sell = any(bool(r.get("creator_sell")) for r in bucket)
        prices = [float(r.get("final_price_sol") or 0.0) for r in bucket
                  if float(r.get("final_price_sol") or 0.0) > 0]
        price_extension = prices[-1] / prices[0] - 1.0 if prices else None
        reserve_raw = int(tx.get("final_virtual_sol_reserves_raw") or 0)
        reserve_sol = reserve_raw / 1e9 if reserve_raw > 0 else 0.0
        reserve_fraction = net_buy_sol / reserve_sol if reserve_sol > 0 else None
        gate = (
            len(buyers) >= min_buyers
            and buy_sol > 0
            and net_buy_sol >= min_net_buy_sol
            and sell_ratio <= max_sell_ratio
            and not creator_sell
            and reserve_fraction is not None
            and reserve_fraction >= min_reserve_fraction
            and price_extension is not None
            and 0.0 <= price_extension <= MAX_PRICE_EXTENSION
        )

        # The replay's signal-candidate logic consumes these aggregated causal
        # buyer/flow fields; execution additionally requires the explicit gate.
        tx["buyer_wallets"] = buyers
        tx["buyer_count"] = len(buyers)
        tx["buy_count"] = sum(int(r.get("buy_count") or 0) for r in bucket)
        tx["buy_sol"] = round(buy_sol, 9)
        tx["sell_sol"] = round(sell_sol, 9)
        tx["net_buy_sol"] = round(net_buy_sol, 9)
        tx["creator_sell"] = creator_sell
        tx["rolling_flow_window_seconds"] = window_seconds
        tx["rolling_flow_buyer_count"] = len(buyers)
        tx["rolling_flow_net_buy_sol"] = round(net_buy_sol, 9)
        tx["rolling_flow_sell_ratio"] = round(sell_ratio, 6) if sell_ratio != float("inf") else None
        tx["rolling_flow_reserve_fraction"] = round(reserve_fraction, 8) if reserve_fraction is not None else None
        tx["rolling_flow_price_extension"] = round(price_extension, 6) if price_extension is not None else None
        tx["rolling_flow_gate_pass"] = bool(gate)
        output.append(tx)
    return output


def build_report(data_dir, out_dir):
    source_path = os.path.join(data_dir, "sniper_transactions_sniper.jsonl")
    if not os.path.isfile(source_path):
        raise FileNotFoundError(
            f"Required transaction-summary input is missing: {source_path}"
        )
    source = read_jsonl(source_path)
    if not source:
        raise RuntimeError(f"Transaction-summary input is empty or unreadable: {source_path}")
    required = {"mint", "observed_at_epoch", "final_price_sol", "final_virtual_sol_reserves_raw"}
    missing = sorted(required - set().union(*(row.keys() for row in source)))
    if missing:
        raise RuntimeError(
            "Transaction-summary schema is missing required fields: " + ", ".join(missing)
        )
    valid_rows = [
        row for row in source
        if row.get("mint") and row.get("observed_at_epoch") is not None
        and row.get("final_price_sol") is not None
        and row.get("final_virtual_sol_reserves_raw") is not None
    ]
    if not valid_rows:
        raise RuntimeError(
            "Transaction-summary input contains no rows with mint, observed time, "
            "price and virtual SOL reserve data."
        )
    source = valid_rows
    source.sort(key=lambda x: (float(x.get("observed_at_epoch") or 0.0),
                               int(x.get("observation_sequence") or 0)))
    results = []
    best_details = {}
    grid = itertools.product(WINDOWS, MIN_BUYERS, MAX_SELL_RATIOS,
                             MIN_NET_BUY_SOL, MIN_RESERVE_FRACTIONS)
    for window, buyers, sell_ratio, net_flow, reserve_fraction in grid:
        rows = rolling_rows(
            source, window, min_buyers=buyers, max_sell_ratio=sell_ratio,
            min_net_buy_sol=net_flow, min_reserve_fraction=reserve_fraction,
        )
        for delay in DELAYS:
            replay = replay_lane(
                rows, latency_seconds=delay, wallet_loss_guard=False,
                positive_entry_flow=True,
            )
            summary = summarize(replay)
            summary.update({
                "window_seconds": window,
                "minimum_distinct_buyers": buyers,
                "maximum_sell_to_buy_ratio": sell_ratio,
                "minimum_net_buy_sol": net_flow,
                "minimum_net_buy_to_virtual_reserve": reserve_fraction,
                "maximum_price_extension": MAX_PRICE_EXTENSION,
            })
            results.append(summary)
            key = (summary["net_pnl_usd"], summary["closed_trades"], summary["entries"])
            variant_key = str((window, buyers, sell_ratio, net_flow, reserve_fraction, delay))
            best_details[variant_key] = {
                "ranking_key": key,
                "entries": replay["entries"],
                "trades": replay["trades"],
                "open_position": replay["open_position"],
                "decisions": replay["decisions"],
            }

    results.sort(key=lambda x: (
        x["net_pnl_usd"], x["profit_factor"] or 0,
        x["closed_trades"], x["entries"]
    ), reverse=True)
    os.makedirs(out_dir, exist_ok=True)
    report = {
        "input_transactions": len(source),
        "variant_count": len(results),
        "method": "causal per-mint rolling observed-time windows; same source stream and conservative delayed later-slot exits",
        "limitations": [
            "Reserve-relative flow uses the final virtual SOL reserve mark in the current transaction as a scale proxy, not an executable quote.",
            "The replay is offline and counterfactual; it does not model RPC inclusion, exact Pump.fun curve quotes, or guaranteed fills.",
            "The same launch may appear in multiple variants; variant P&Ls are paired comparisons, not additive independent samples.",
            "Small sample sizes and overlapping windows require validation on multiple independent sessions.",
            "No candidate threshold is promoted into live paper strategy configuration by this report.",
        ],
        "ranked_variants": results,
        "top_variant_details": {
            str((item["window_seconds"], item["minimum_distinct_buyers"],
                 item["maximum_sell_to_buy_ratio"], item["minimum_net_buy_sol"],
                 item["minimum_net_buy_to_virtual_reserve"], item["latency_seconds"])):
            best_details[str((item["window_seconds"], item["minimum_distinct_buyers"],
                              item["maximum_sell_to_buy_ratio"], item["minimum_net_buy_sol"],
                              item["minimum_net_buy_to_virtual_reserve"], item["latency_seconds"]))]
            for item in results[:10]
        },
    }
    with open(os.path.join(out_dir, "positive_flow_research.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    lines = [
        "# Rolling positive-entry-flow research", "",
        f"Input transaction summaries: {len(source)}",
        f"Variants evaluated: {len(results)}", "",
        "| Rank | Window | Buyers | Max sell ratio | Min net SOL | Min reserve fraction | Delay | Entries | Closed | W/L | Net P&L | PF |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for rank, item in enumerate(results[:30], 1):
        pf = f'{item["profit_factor"]:.3f}' if item["profit_factor"] is not None else "n/a"
        lines.append(
            f'| {rank} | {item["window_seconds"]:.1f}s | {item["minimum_distinct_buyers"]} | '
            f'{item["maximum_sell_to_buy_ratio"]:.2f} | {item["minimum_net_buy_sol"]:.2f} | '
            f'{item["minimum_net_buy_to_virtual_reserve"]:.4f} | {item["latency_seconds"]:.1f}s | '
            f'{item["entries"]} | {item["closed_trades"]} | {item["wins"]}/{item["losses"]} | '
            f'${item["net_pnl_usd"]:.4f} | {pf} |'
        )
    lines += ["", "## Interpretation", *[f"- {x}" for x in report["limitations"]]]
    with open(os.path.join(out_dir, "positive_flow_research.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return {"input_transactions": len(source), "variant_count": len(results),
            "top_variants": results[:10]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="./data")
    parser.add_argument("--out", default="./report")
    args = parser.parse_args()
    print(json.dumps(build_report(args.data_dir, args.out), indent=2))


if __name__ == "__main__":
    main()
