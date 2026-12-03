#!/usr/bin/env python3
"""Run the chronological single-wallet sniper executable-value replay."""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pumpbot.sniper_event_sim import (
    DEFAULT_GAS_USD, DEFAULT_SOL_USD, build_event_simulation,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run15-data", required=True)
    parser.add_argument("--run16-data", required=True)
    parser.add_argument("--run17-data", required=True)
    parser.add_argument("--out", default="./report")
    parser.add_argument("--sol-usd", type=float, default=DEFAULT_SOL_USD)
    parser.add_argument("--wallet-usd", type=float, default=10.0)
    parser.add_argument("--stake-usd", type=float, default=1.0)
    parser.add_argument("--gas-usd", type=float, default=DEFAULT_GAS_USD)
    parser.add_argument("--delay-seconds", type=float, default=0.5)
    parser.add_argument("--entry-timeout-seconds", type=float, default=3.0)
    parser.add_argument("--take-profit", type=float, default=0.20)
    parser.add_argument("--stop-loss", type=float, default=-0.12)
    parser.add_argument("--max-hold-seconds", type=float, default=30.0)
    parser.add_argument("--candidate-file", default="sniper_v2_trades_sniper.jsonl")
    parser.add_argument("--min-entry-buy-sol", type=float, default=1.0)
    args = parser.parse_args()

    report = build_event_simulation(
        {"run15": args.run15_data, "run16": args.run16_data, "run17": args.run17_data},
        args.out,
        sol_usd=args.sol_usd,
        wallet_usd=args.wallet_usd,
        stake_usd=args.stake_usd,
        gas_usd=args.gas_usd,
        delay_seconds=args.delay_seconds,
        entry_timeout_seconds=args.entry_timeout_seconds,
        take_profit_pct=args.take_profit,
        stop_loss_pct=args.stop_loss,
        max_hold_seconds=args.max_hold_seconds,
        candidate_file=args.candidate_file,
        min_entry_buy_sol=args.min_entry_buy_sol,
    )
    for label, summary in report["sessions"].items():
        print(
            f"{label}: candidates={summary['candidate_count']} "
            f"entries={summary['entries_filled']} closed={summary['closed_trades']} "
            f"W/L={summary['wins']}/{summary['losses']} "
            f"net={summary['net_realized_pnl_usd']:.4f} USD "
            f"PF={summary['profit_factor']} DD={summary['max_drawdown_usd']:.4f}"
        )
    print("pooled:", report["pooled_sessions"])


if __name__ == "__main__":
    main()
