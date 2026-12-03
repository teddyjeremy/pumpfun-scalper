#!/usr/bin/env python3
"""One-pass descriptive replay of the original Pump.fun sniper archives.

This is a historical feature/outcome audit, not an execution simulator. It uses
only SOL-quoted tape rows from Runs 1-17, whose t_plus field is comparable enough
for early-window cohort analysis. Future marks are labels only, never fills.

Example:
  python scripts/analyze_sniper_history.py --archives-dir /path/to/archives
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any

SNAPSHOTS = (1.0, 3.0, 5.0, 10.0)
RUNS = tuple(range(1, 18))


def _number(value: Any, default: float = 0.0) -> float:
    return float(value) if isinstance(value, (int, float)) else default


def _tape_path(names: set[str], run: int) -> str | None:
    preferred = (
        "data/sniper_tape_block_ordered_sniper.jsonl"
        if run >= 16 else "data/sniper_tape_sniper.jsonl"
    )
    return preferred if preferred in names else None


def _read_run(archive: Path, run: int) -> list[dict[str, Any]]:
    with zipfile.ZipFile(archive) as zf:
        tape_path = _tape_path(set(zf.namelist()), run)
        if tape_path is None:
            return []
        by_mint: dict[str, list[tuple]] = defaultdict(list)
        with zf.open(tape_path) as stream:
            for raw in stream:
                try:
                    event = json.loads(raw)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue
                if event.get("quote_mint") != "SOL":
                    continue
                mint = event.get("mint")
                price = _number(event.get("price_sol"), -1.0)
                if not mint or price <= 0:
                    continue
                by_mint[str(mint)].append((
                    _number(event.get("t_plus")),
                    int(event.get("slot") or 0),
                    str(event.get("side") or "").lower(),
                    _number(event.get("sol_amount_raw")) / 1_000_000_000,
                    event.get("trader"),
                    event.get("creator"),
                    price,
                ))

    result: list[dict[str, Any]] = []
    for mint, events in by_mint.items():
        events.sort(key=lambda row: (row[0], row[1]))
        if not events:
            continue
        first_price = events[0][6]
        for horizon in SNAPSHOTS:
            eligible = [i for i, row in enumerate(events) if row[0] <= horizon]
            if not eligible:
                continue
            index = eligible[-1]
            snapshot = events[index]
            snapshot_time, _, _, _, _, _, snapshot_price = snapshot
            early = events[: index + 1]
            buys = [row for row in early if row[2] == "buy"]
            sells = [row for row in early if row[2] == "sell"]
            buyers = {
                row[4] for row in buys
                if row[4] and row[4] != row[5]
            }
            buy_sol = sum(row[3] for row in buys if row[4] != row[5])
            sell_sol = sum(row[3] for row in sells)
            creator_sells = sum(
                1 for row in sells if row[4] and row[4] == row[5]
            )
            future = [row for row in events if row[0] > snapshot_time]

            def forward_mark(seconds: float) -> float | None:
                mark = next(
                    (row[6] for row in future if row[0] >= snapshot_time + seconds),
                    None,
                )
                return mark / snapshot_price - 1.0 if mark else None

            next_30 = [row for row in future if row[0] <= snapshot_time + 30.0]
            result.append({
                "run": run,
                "mint": mint,
                "snapshot_seconds": horizon,
                "snapshot_t_plus": snapshot_time,
                "early_event_count": len(early),
                "distinct_non_creator_buyers": len(buyers),
                "non_creator_buy_sol": buy_sol,
                "sell_sol": sell_sol,
                "net_buy_sol": buy_sol - sell_sol,
                "sell_to_buy_ratio": sell_sol / buy_sol if buy_sol > 0 else None,
                "creator_sell_count": creator_sells,
                "price_move_from_first": snapshot_price / first_price - 1.0,
                "forward_30s_return": forward_mark(30.0),
                "max_forward_30s_mark": max(
                    (row[6] / snapshot_price - 1.0 for row in next_30),
                    default=None,
                ),
                "min_forward_30s_mark": min(
                    (row[6] / snapshot_price - 1.0 for row in next_30),
                    default=None,
                ),
            })
    return result


def _stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    values = [row["forward_30s_return"] for row in rows
              if row["forward_30s_return"] is not None]
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "median": statistics.median(values),
        "mean": statistics.fmean(values),
        "positive_rate": sum(value > 0 for value in values) / len(values),
    }


def _summarize(rows: list[dict[str, Any]]) -> str:
    lines = [
        "# Original sniper archive: one-pass historical replay",
        "",
        "Runs 1-17 only. All rows are SOL-quoted. Features are measured using",
        "events observed by the snapshot; the 30-second forward mark is an",
        "outcome label, not an executable fill. No thresholds were optimized.",
        "",
        "| Snapshot | All launches with 30s mark | Median return | Mean return | Positive |",
        "|---:|---:|---:|---:|---:|",
    ]
    for horizon in SNAPSHOTS:
        subset = [r for r in rows if r["snapshot_seconds"] == horizon
                  and r["forward_30s_return"] is not None]
        s = _stats(subset)
        lines.append(
            f"| {horizon:g}s | {s.get('n', 0)} | "
            f"{s.get('median', 0):.2%} | {s.get('mean', 0):.2%} | "
            f"{s.get('positive_rate', 0):.1%} |"
        )
    lines += ["", "## Stable early-demand cohort", "",
              "Definition: price remains within -5% to +5% of the first observed",
              "mark; at least two distinct non-creator buyers; positive net SOL",
              "flow; and no creator sell by the snapshot.", "",
              "| Snapshot | n | Median 30s return | Mean 30s return | Positive |",
              "|---:|---:|---:|---:|---:|"]
    for horizon in SNAPSHOTS:
        subset = [
            r for r in rows
            if r["snapshot_seconds"] == horizon
            and r["forward_30s_return"] is not None
            and -0.05 <= r["price_move_from_first"] <= 0.05
            and r["distinct_non_creator_buyers"] >= 2
            and r["net_buy_sol"] > 0
            and r["creator_sell_count"] == 0
        ]
        s = _stats(subset)
        lines.append(
            f"| {horizon:g}s | {s.get('n', 0)} | "
            f"{s.get('median', 0):.2%} | {s.get('mean', 0):.2%} | "
            f"{s.get('positive_rate', 0):.1%} |"
        )
    lines += [
        "",
        "## Interpretation",
        "",
        "- This analysis describes selection and forward marks; it does not",
        "  establish profitability after curve impact, fees, latency, or gas.",
        "- A positive average or a high win rate is not sufficient if the",
        "  forward move is smaller than the round-trip cost hurdle.",
        "- Do not tune these windows or thresholds against this same dataset.",
        "- Use the exact curve execution replay for any candidate that is",
        "  eventually selected. Missing future marks are not zero returns.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archives-dir", type=Path, required=True)
    parser.add_argument("--output-csv", type=Path,
                        default=Path("sniper_historical_features.csv"))
    parser.add_argument("--summary-md", type=Path,
                        default=Path("sniper_historical_summary.md"))
    args = parser.parse_args()

    rows: list[dict[str, Any]] = []
    for run in RUNS:
        archive = args.archives_dir / f"pumpfun-launch-sniper-{run}.zip"
        if not archive.exists():
            print(f"Run {run}: archive missing; skipped")
            continue
        run_rows = _read_run(archive, run)
        rows.extend(run_rows)
        print(f"Run {run}: {len(run_rows)} snapshot rows")

    args.output_csv.parent.mkdir(parents=True, exist_ok=True)
    with args.output_csv.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]) if rows else [])
        if rows:
            writer.writeheader()
            writer.writerows(rows)
    args.summary_md.write_text(_summarize(rows), encoding="utf-8")
    print(f"Wrote {len(rows)} rows to {args.output_csv}")
    print(f"Wrote summary to {args.summary_md}")


if __name__ == "__main__":
    main()
