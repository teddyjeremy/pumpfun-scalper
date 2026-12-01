#!/usr/bin/env python3
"""Build an all-launch first-30-second research cohort from raw sniper tapes.

Descriptive research only: wallet co-occurrence is not proof of common ownership,
funding, coordination, or future performance.
"""
from __future__ import annotations
import argparse, json, os
from collections import defaultdict
from statistics import mean


def read_jsonl(path):
    rows = []
    if not os.path.exists(path):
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


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def build_first30_cohort(launches, tape):
    by_mint = defaultdict(list)
    for row in tape:
        age = _number(row.get("t_plus"))
        mint = row.get("mint")
        if mint and age is not None and 0 <= age <= 30:
            by_mint[str(mint)].append(row)

    coins, wallet_map = [], {}
    for launch in launches:
        mint = str(launch.get("mint") or "")
        if not mint:
            continue
        rows = sorted(by_mint.get(mint, []), key=lambda x: (
            _number(x.get("t_plus")) or 0, int(x.get("slot") or 0),
            str(x.get("signature") or "")))
        priced = [(x, _number(x.get("price_sol"))) for x in rows]
        priced = [(x, p) for x, p in priced if p is not None and p > 0]
        first_price = priced[0][1] if priced else None
        last_price = priced[-1][1] if priced else None
        high = max((p for _, p in priced), default=None)
        low = min((p for _, p in priced), default=None)
        buys = [x for x in rows if x.get("side") == "buy"]
        sells = [x for x in rows if x.get("side") == "sell"]
        buy_sol = sum((_number(x.get("sol_amount_raw")) or 0) / 1e9 for x in buys)
        sell_sol = sum((_number(x.get("sol_amount_raw")) or 0) / 1e9 for x in sells)
        creator = str(launch.get("creator") or "")
        buyers = sorted({str(x.get("trader")) for x in buys if x.get("trader") and str(x.get("trader")) != creator})
        sellers = sorted({str(x.get("trader")) for x in sells if x.get("trader") and str(x.get("trader")) != creator})
        ages = [_number(x.get("t_plus")) for x in rows]
        ages = [x for x in ages if x is not None]
        ret = last_price / first_price - 1 if first_price and last_price else None
        coin = {
            "mint": mint, "symbol": launch.get("symbol"), "creator": creator or None,
            "quote_mint": launch.get("quote_mint", "SOL"),
            "launch_slot": launch.get("slot"), "create_signature": launch.get("create_signature"),
            "first30_event_count": len(rows), "first30_buy_events": len(buys),
            "first30_sell_events": len(sells), "first30_unique_buyers": len(buyers),
            "first30_unique_sellers": len(sellers), "first30_buy_sol": round(buy_sol, 9),
            "first30_sell_sol": round(sell_sol, 9), "first30_net_buy_sol": round(buy_sol-sell_sol, 9),
            "first30_first_observed_t_plus": min(ages) if ages else None,
            "first30_last_observed_t_plus": max(ages) if ages else None,
            "first30_tape_reached_30s": bool(ages and max(ages) >= 30),
            "first30_price_first": first_price, "first30_price_last": last_price,
            "first30_return": ret,
            "first30_max_upside": high / first_price - 1 if first_price and high else None,
            "first30_max_drawdown": low / first_price - 1 if first_price and low else None,
            "early_buyers": buyers, "early_sellers": sellers,
            "creator_sold_first30": bool(creator and any(x.get("side") == "sell" and x.get("trader") == creator for x in rows)),
            "tape_rows": rows,
        }
        coins.append(coin)
        roles = defaultdict(set)
        for wallet in buyers: roles[wallet].add("early_buyer")
        for wallet in sellers: roles[wallet].add("early_seller")
        if creator and any(x.get("trader") == creator for x in rows): roles[creator].add("creator")
        for wallet, wallet_roles in roles.items():
            item = wallet_map.setdefault(wallet, {"wallet": wallet, "launches_seen": 0,
                "early_buyer": 0, "early_seller": 0, "creator": 0,
                "coin_first30_returns": [], "mints": []})
            item["launches_seen"] += 1
            item["early_buyer"] += int("early_buyer" in wallet_roles)
            item["early_seller"] += int("early_seller" in wallet_roles)
            item["creator"] += int("creator" in wallet_roles)
            item["mints"].append(mint)
            if ret is not None: item["coin_first30_returns"].append(ret)

    wallets = []
    for item in wallet_map.values():
        returns = item.pop("coin_first30_returns")
        item["mean_coin_first30_return"] = mean(returns) if returns else None
        item["mints"] = sorted(set(item["mints"]))
        wallets.append(item)
    wallets.sort(key=lambda x: (x["launches_seen"], x["early_buyer"]), reverse=True)
    coins.sort(key=lambda x: x["mint"])
    return {
        "schema_version": 1, "launch_count": len(coins),
        "coins_with_first30_events": sum(x["first30_event_count"] > 0 for x in coins),
        "coins_with_no_trade_events_in_first30": sum(x["first30_event_count"] == 0 for x in coins),
        "coins_with_tape_trade_at_or_after_30s": sum(x["first30_tape_reached_30s"] for x in coins),
        "coins_without_trade_at_or_after_30s": sum(not x["first30_tape_reached_30s"] for x in coins),
        # Backward-compatible alias; this describes trade activity, not capture completeness.
        "coins_without_trade_evidence_to_30s": sum(not x["first30_tape_reached_30s"] for x in coins),
        "unique_early_wallets": len(wallets), "coins": coins, "wallet_cohorts": wallets,
        "limitations": [
            "A trade at or after t+30 proves observed tape reached that age; absence means only that no such trade appears in the recorded tape.",
            "The first-30 event count measures observed trades, not capture completeness. A coin with no trade after t+30 may simply have had no later trades.",
            "A complete observation window requires independent feed/session coverage evidence as well as tape timestamps.",
            "Wallet co-occurrence and coin returns are descriptive associations, not proof of wallet skill, common ownership, funding, or coordination.",
            "Creator/funder graph enrichment requires separate authoritative account-creation and funding-transaction lookups; this report does not invent those links.",
            "First30 reserve marks are not executable P&L and exclude order impact, fees, latency, and failed fills."
        ],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="./data")
    parser.add_argument("--out", default="./report")
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)
    report = build_first30_cohort(
        read_jsonl(os.path.join(args.data_dir, "sniper_launches_sniper.jsonl")),
        read_jsonl(os.path.join(args.data_dir, "sniper_tape_sniper.jsonl")))
    with open(os.path.join(args.out, "sniper_first30_cohort.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, sort_keys=True)
    lines = [
        "# First 30-second all-launch cohort",
        f"- Launches: **{report['launch_count']}**",
        f"- Coins with first-30-second tape events: **{report['coins_with_first30_events']}**",
        f"- Coins with observed trade at/after t+30s: **{report['coins_with_tape_trade_at_or_after_30s']}**",
        f"- Coins with no observed trade events in the first 30 seconds: **{report['coins_with_no_trade_events_in_first30']}**",
        f"- Coins with a trade at or after t+30s: **{report['coins_with_tape_trade_at_or_after_30s']}**",
        f"- Coins without a trade at or after t+30s (not a capture-failure metric): **{report['coins_without_trade_at_or_after_30s']}**",
        f"- Unique early wallets: **{report['unique_early_wallets']}**",
        "", "## Most recurrent early wallets (descriptive, not predictive)"
    ]
    for w in report["wallet_cohorts"][:50]:
        avg = f"{w['mean_coin_first30_return']:.2%}" if w["mean_coin_first30_return"] is not None else "n/a"
        lines.append(f"- {w['wallet']}: {w['launches_seen']} launches; early buys {w['early_buyer']}; early sells {w['early_seller']}; creator roles {w['creator']}; associated mean first30 return {avg}")
    lines += ["", "## Limitations"] + [f"- {x}" for x in report["limitations"]]
    with open(os.path.join(args.out, "sniper_first30_cohort.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k not in ("coins", "wallet_cohorts")}, indent=2))


if __name__ == "__main__":
    main()
