"""Chronological, one-wallet executable-value replay for Pump.fun launch sniper research.

Research-only. Reuses the exact integer curve quote and observed-transition helpers
from curve_replay.py. It does not submit transactions or claim confirmed inclusion.
"""
from __future__ import annotations

import csv
import json
import os
from collections import Counter, defaultdict

from pumpbot.curve_replay import (
    apply_external_trade,
    quote_buy_exact_quote_in,
    quote_sell_exact_tokens,
    read_jsonl,
    validate_observed_transition,
)

LAMPORTS_PER_SOL = 1_000_000_000
DEFAULT_SOL_USD = 71.69
DEFAULT_STAKE_USD = 1.0
DEFAULT_WALLET_USD = 10.0
DEFAULT_GAS_USD = 0.0285
DEFAULT_DELAY_SECONDS = 0.5
DEFAULT_TAKE_PROFIT = 0.20
DEFAULT_STOP_LOSS = -0.12
DEFAULT_MAX_HOLD_SECONDS = 30.0
MAX_FORMULA_ERROR = 1e-4


def _fee_bps(event: dict) -> tuple[int, int]:
    return int(event.get("fee_bps") or 0), int(event.get("creator_fee_bps") or 0)


def _load_dataset(
    data_dir: str,
    candidate_file: str = "sniper_v2_trades_sniper.jsonl",
    min_entry_buy_sol: float | None = 1.0,
) -> tuple[list[dict], dict, dict, dict]:
    trades = read_jsonl(os.path.join(data_dir, candidate_file))
    transactions = read_jsonl(os.path.join(data_dir, "sniper_transactions_sniper.jsonl"))
    tape = read_jsonl(os.path.join(data_dir, "sniper_tape_block_ordered_sniper.jsonl"))
    launches = {
        row["mint"]: row for row in read_jsonl(os.path.join(data_dir, "sniper_launches_sniper.jsonl"))
        if row.get("mint")
    }
    candidates = [
        t for t in trades
        if min_entry_buy_sol is None
        or float(t.get("entry_buy_sol") or 0.0) >= min_entry_buy_sol
    ]
    candidate_mints = {str(t["mint"]) for t in candidates}

    tx_lookup = {}
    for row in transactions:
        key = (str(row.get("mint") or ""), str(row.get("signature") or ""))
        if key[0] in candidate_mints and key[1] and row.get("observation_sequence") is not None:
            tx_lookup[key] = row

    grouped = defaultdict(list)
    for source_index, row in enumerate(tape):
        mint = str(row.get("mint") or "")
        signature = str(row.get("signature") or "")
        if mint not in candidate_mints or not signature or row.get("quote_mint") != "SOL":
            continue
        if not row.get("virtual_sol_reserves_raw") or not row.get("virtual_token_reserves_raw"):
            continue
        grouped[(mint, signature)].append((source_index, row))

    missing = [key for key in grouped if key not in tx_lookup]
    if missing:
        raise ValueError(
            f"{len(missing)} candidate-mint tape transactions lack global observation_sequence; "
            "refusing to invent cross-mint chronology"
        )

    timeline = []
    for key, indexed_rows in grouped.items():
        tx = tx_lookup[key]
        rows = [row for _, row in sorted(
            indexed_rows,
            key=lambda pair: (
                pair[1].get("block_event_index") is None,
                pair[1].get("block_event_index") if pair[1].get("block_event_index") is not None else pair[0],
                pair[0],
            ),
        )]
        sequence = int(tx["observation_sequence"])
        timeline.append({
            "mint": key[0],
            "signature": key[1],
            "sequence": sequence,
            "observed_at": float(tx.get("observed_at_epoch") or tx.get("timestamp") or 0),
            "slot": int(tx.get("slot") or (rows[-1].get("slot") or 0)),
            "rows": rows,
            "summary": tx,
        })

    timeline.sort(key=lambda x: (x["sequence"], x["slot"], x["mint"], x["signature"]))
    for previous, current in zip(timeline, timeline[1:]):
        if current["observed_at"] < previous["observed_at"]:
            raise ValueError(
                "observed_at_epoch regresses against observation_sequence: "
                f"{previous['sequence']} -> {current['sequence']}"
            )
        if current["slot"] < previous["slot"]:
            raise ValueError(
                "slot regresses against observation_sequence: "
                f"{previous['sequence']} -> {current['sequence']}"
            )
    seq_counts = Counter(x["sequence"] for x in timeline)
    duplicates = [seq for seq, count in seq_counts.items() if count > 1]
    if duplicates:
        raise ValueError(
            f"duplicate global observation_sequence values on candidate mint tapes: {duplicates[:10]}"
        )

    event_index = {(x["mint"], x["signature"]): x for x in timeline}
    candidate_rows = []
    for trade in candidates:
        key = (str(trade["mint"]), str(trade.get("entry_signature") or ""))
        event = event_index.get(key)
        if event is None:
            candidate_rows.append({**trade, "_missing_entry_event": True})
            continue
        recorded_sequence = trade.get("entry_sequence")
        if recorded_sequence is not None and int(recorded_sequence) != event["sequence"]:
            raise ValueError(f"entry sequence mismatch for {trade.get('symbol')} / {trade['mint']}")
        # Older transaction-lane ledgers did not persist the global sequence.
        # Resolve it from the exact (mint, signature) transaction index instead
        # of guessing from second-resolution timestamps.
        candidate_rows.append({
            **trade, "entry_sequence": event["sequence"],
            "_missing_entry_event": False,
        })

    candidate_rows.sort(key=lambda t: (
        int(t.get("entry_sequence") or 0), str(t.get("mint") or "")
    ))
    return candidate_rows, timeline, event_index, launches


def _validate_and_apply(state: dict | None, previous_observed: dict | None,
                        rows: list[dict], max_formula_error: float) -> tuple[dict | None, dict, float]:
    """Validate every event in a complete transaction, then replay it to our curve."""
    max_error = 0.0
    observed_previous = previous_observed
    next_state = dict(state) if state is not None else None
    if any(int(event.get("cashback_bps") or 0) > 0 or int(event.get("cashback_fee_raw") or 0) > 0 for event in rows):
        raise ValueError("unsupported_cashback_mode")
    for event in rows:
        if observed_previous is not None:
            check = validate_observed_transition(observed_previous, event, max_formula_error)
            if not check["ok"]:
                raise ValueError(check.get("reason") or "observed_transition_invalid")
            max_error = max(max_error, float(check.get("relative_error") or 0.0))
        if next_state is not None:
            next_state = apply_external_trade(next_state, event)
        observed_previous = event
    return next_state, rows[-1], max_error


def _liquidation(state: dict, tokens: int, event: dict, sol_usd: float) -> dict:
    protocol, creator = _fee_bps(event)
    quote = quote_sell_exact_tokens(
        tokens, int(state["virtual_quote_reserves"]),
        int(state["virtual_token_reserves"]), protocol, creator,
    )
    proceeds = quote["net_quote_out"] / LAMPORTS_PER_SOL * sol_usd
    return {
        "proceeds_usd": proceeds,
        "gross_lamports": quote["gross_quote_out"],
        "net_lamports": quote["net_quote_out"],
        "fee_lamports": quote["total_fees"],
        "protocol_fee_bps": protocol,
        "creator_fee_bps": creator,
    }


def _equity(wallet_cash: float, position: dict | None, sol_usd: float) -> float | None:
    if position is None:
        return wallet_cash
    if position.get("terminal_status"):
        return None
    try:
        mark = _liquidation(
            position["curve_state"], position["tokens_raw"],
            position["last_event"], sol_usd,
        )["proceeds_usd"]
        return wallet_cash + mark
    except (ValueError, ZeroDivisionError):
        # An invalid liquidation quote is not equivalent to zero inventory.
        # Returning cash alone would silently erase the value of the open position.
        return None


def _drawdown(peak: float, equity: float) -> float:
    return max(0.0, peak - equity)


def simulate_dataset(
    data_dir: str,
    *,
    run_label: str,
    sol_usd: float = DEFAULT_SOL_USD,
    wallet_usd: float = DEFAULT_WALLET_USD,
    stake_usd: float = DEFAULT_STAKE_USD,
    gas_usd: float = DEFAULT_GAS_USD,
    delay_seconds: float = DEFAULT_DELAY_SECONDS,
    entry_timeout_seconds: float = 3.0,
    take_profit_pct: float = DEFAULT_TAKE_PROFIT,
    stop_loss_pct: float = DEFAULT_STOP_LOSS,
    max_hold_seconds: float = DEFAULT_MAX_HOLD_SECONDS,
    max_formula_error: float = MAX_FORMULA_ERROR,
    source_complete: bool = True,
    candidate_file: str = "sniper_v2_trades_sniper.jsonl",
    min_entry_buy_sol: float | None = 1.0,
) -> dict:
    if min(sol_usd, wallet_usd, stake_usd) <= 0 or gas_usd < 0 or delay_seconds < 0 or entry_timeout_seconds <= 0:
        raise ValueError("invalid wallet, stake, SOL price, gas, or delay")
    if min_entry_buy_sol is not None and min_entry_buy_sol < 0:
        raise ValueError("minimum entry buy volume cannot be negative")
    candidates, timeline, event_index, launches = _load_dataset(
        data_dir, candidate_file=candidate_file,
        min_entry_buy_sol=min_entry_buy_sol,
    )
    candidate_by_seq = {}
    candidate_ledger = []
    for trade in candidates:
        if trade.get("_missing_entry_event"):
            candidate_ledger.append({
                "mint": trade.get("mint"), "symbol": trade.get("symbol"),
                "entry_sequence": trade.get("entry_sequence"),
                "status": "skipped", "reason": "entry_signature_missing_from_candidate_tape",
            })
        else:
            candidate_by_seq[int(trade["entry_sequence"])] = trade

    cash = float(wallet_usd)
    peak_equity = float(wallet_usd)
    max_dd = 0.0
    position = None
    pending_entry = None
    pending_exit = None
    trades_ledger = []
    equity_ledger = []
    skipped = Counter()
    last_observed_by_mint = {}
    max_path_error = 0.0

    for event in timeline:
        now = float(event["observed_at"])
        mint = event["mint"]
        rows = event["rows"]
        final_event = rows[-1]

        # Do not let an unfilled entry order lock the only wallet indefinitely.
        if pending_entry is not None and now > pending_entry["expires_at"]:
            skipped["entry_fill_timeout"] += 1
            candidate_ledger.append({
                "mint": pending_entry["mint"], "symbol": pending_entry["symbol"],
                "entry_sequence": pending_entry["entry_sequence"],
                "status": "unfilled", "reason": "entry_fill_timeout",
            })
            pending_entry = None

        # A wall-clock timer can fire between transactions. The previous observed
        # slot on this mint is the last safe trigger boundary before the timer.
        if position is not None and not position.get("terminal_status") and pending_exit is None:
            timer_at = position["entry_observed_at"] + max_hold_seconds
            if now >= timer_at:
                pending_exit = {
                    "reason": "time_cap",
                    "trigger_at": timer_at,
                    "not_before": timer_at + delay_seconds,
                    "trigger_slot": position["last_mint_slot"],
                    "trigger_sequence": None,
                }

        # Process the currently open position only on its mint's transactions.
        if (position is not None and not position.get("terminal_status")
                and mint == position["mint"] and event["sequence"] > position["entry_sequence"]):
            try:
                new_state, last_row, err = _validate_and_apply(
                    position["curve_state"], position["last_observed_event"],
                    rows, max_formula_error,
                )
                max_path_error = max(max_path_error, err)
                position["curve_state"] = new_state
                position["last_observed_event"] = last_row
                position["last_event"] = last_row
                position["last_mint_slot"] = event["slot"]
                position["last_mint_observed_at"] = now
            except ValueError as exc:
                position["terminal_status"] = f"curve_path_invalid:{exc}"
                position["path_error"] = {
                    "reason": str(exc), "sequence": event["sequence"],
                    "slot": event["slot"], "signature": event["signature"],
                    "observed_at": now,
                }
                # Keep the last valid event/curve state; the new reserve state is unknown.
                new_state = None

            if position.get("terminal_status"):
                # Do not fabricate a liquidation after a broken or completed curve path.
                pass
            elif pending_exit is not None:
                if (
                    event["slot"] > int(pending_exit["trigger_slot"])
                    and now >= float(pending_exit["not_before"])
                ):
                    try:
                        quote = _liquidation(position["curve_state"], position["tokens_raw"],
                                             final_event, sol_usd)
                        pnl = quote["proceeds_usd"] - stake_usd - gas_usd
                        cash += quote["proceeds_usd"] - gas_usd
                        trades_ledger.append({
                            "mint": position["mint"], "symbol": position["symbol"],
                            "entry_sequence": position["entry_sequence"],
                            "entry_slot": position["entry_slot"],
                            "entry_signature": position["entry_signature"],
                            "entry_fill_sequence": position["entry_fill_sequence"],
                            "entry_fill_slot": position["entry_fill_slot"],
                            "entry_fill_signature": position["entry_fill_signature"],
                            "entry_observed_at": position["entry_observed_at"],
                            "exit_trigger": pending_exit["reason"],
                            "exit_trigger_sequence": pending_exit["trigger_sequence"],
                            "exit_trigger_slot": pending_exit["trigger_slot"],
                            "exit_fill_sequence": event["sequence"],
                            "exit_fill_slot": event["slot"],
                            "exit_fill_signature": event["signature"],
                            "exit_observed_at": now,
                            "hold_seconds": now - position["entry_observed_at"],
                            "stake_usd": stake_usd,
                            "proceeds_usd": quote["proceeds_usd"],
                            "gas_usd": gas_usd,
                            "pnl_usd": pnl,
                            "return_pct": pnl / stake_usd * 100.0,
                            "exit_fee_lamports": quote["fee_lamports"],
                            "exit_protocol_fee_bps": quote["protocol_fee_bps"],
                            "exit_creator_fee_bps": quote["creator_fee_bps"],
                            "max_observed_formula_relative_error": position["max_formula_error"],
                            "status": "closed",
                        })
                        position = None
                        pending_exit = None
                    except ValueError:
                        position["terminal_status"] = "exit_quote_invalid"
            else:
                try:
                    mark = _liquidation(position["curve_state"], position["tokens_raw"],
                                        final_event, sol_usd)
                    executable_return = mark["proceeds_usd"] / stake_usd - 1.0
                    reason = (
                        "take_profit" if executable_return >= take_profit_pct
                        else "stop_loss" if executable_return <= stop_loss_pct
                        else None
                    )
                    if reason:
                        pending_exit = {
                            "reason": reason,
                            "trigger_at": now,
                            "not_before": now + delay_seconds,
                            "trigger_slot": event["slot"],
                            "trigger_sequence": event["sequence"],
                            "trigger_executable_return_pct": executable_return * 100.0,
                        }
                except ValueError:
                    position["terminal_status"] = "exit_quote_invalid"

        # A pending entry waits for a later-slot transaction on its own mint,
        # after the 500ms callback delay. Validate all intervening complete events.
        if pending_entry is not None and mint == pending_entry["mint"]:
            try:
                _, last_row, err = _validate_and_apply(
                    None, pending_entry["last_observed_event"], rows, max_formula_error
                )
                pending_entry["last_observed_event"] = last_row
                pending_entry["max_formula_error"] = max(pending_entry["max_formula_error"], err)
            except ValueError as exc:
                skipped[str(exc)] += 1
                candidate_ledger.append({
                    "mint": pending_entry["mint"], "symbol": pending_entry["symbol"],
                    "entry_sequence": pending_entry["entry_sequence"],
                    "status": "skipped", "reason": f"entry_path_invalid:{exc}",
                })
                pending_entry = None
            if pending_entry is not None and (
                event["slot"] > pending_entry["trigger_slot"]
                and now >= pending_entry["not_before"]
            ):
                launch = launches.get(mint, {})
                if launch.get("is_cashback_enabled") or any(
                    int(row.get("cashback_bps") or 0) > 0 or int(row.get("cashback_fee_raw") or 0) > 0
                    for row in rows
                ):
                    skipped["unsupported_cashback_mode"] += 1
                    candidate_ledger.append({
                        "mint": mint, "symbol": pending_entry["symbol"],
                        "entry_sequence": pending_entry["entry_sequence"],
                        "status": "skipped", "reason": "unsupported_cashback_mode",
                    })
                    pending_entry = None
                elif cash + 1e-12 < stake_usd:
                    skipped["insufficient_wallet_cash"] += 1
                    candidate_ledger.append({
                        "mint": mint, "symbol": pending_entry["symbol"],
                        "entry_sequence": pending_entry["entry_sequence"],
                        "status": "skipped", "reason": "insufficient_wallet_cash",
                    })
                    pending_entry = None
                else:
                    try:
                        vq = int(final_event["virtual_sol_reserves_raw"])
                        vt = int(final_event["virtual_token_reserves_raw"])
                        protocol, creator = _fee_bps(final_event)
                        spend_lamports = int(round(stake_usd / sol_usd * LAMPORTS_PER_SOL))
                        buy = quote_buy_exact_quote_in(spend_lamports, vq, vt, protocol, creator)
                        real_tokens = int(final_event.get("real_token_reserves_raw") or 0)
                        if real_tokens and buy["tokens_out"] >= real_tokens:
                            raise ValueError("entry_would_complete_curve")
                        state = {
                            "virtual_quote_reserves": vq + buy["net_quote_in"],
                            "virtual_token_reserves": vt - buy["tokens_out"],
                        }
                        if real_tokens:
                            state["real_token_reserves"] = real_tokens - buy["tokens_out"]
                        cash -= stake_usd
                        position = {
                            "mint": mint, "symbol": pending_entry["symbol"],
                            "entry_sequence": pending_entry["entry_sequence"],
                            "entry_slot": pending_entry["trigger_slot"],
                            "entry_signature": pending_entry["entry_signature"],
                            "entry_fill_sequence": event["sequence"],
                            "entry_fill_slot": event["slot"],
                            "entry_fill_signature": event["signature"],
                            "entry_observed_at": now,
                            "tokens_raw": buy["tokens_out"],
                            "curve_state": state,
                            "last_observed_event": final_event,
                            "last_event": final_event,
                            "last_mint_slot": event["slot"],
                            "last_mint_observed_at": now,
                            "entry_protocol_fee_bps": protocol,
                            "entry_creator_fee_bps": creator,
                            "entry_fee_lamports": buy["total_fees"],
                            "max_formula_error": pending_entry["max_formula_error"],
                            "terminal_status": None,
                        }
                        candidate_ledger.append({
                            "mint": mint, "symbol": pending_entry["symbol"],
                            "entry_sequence": pending_entry["entry_sequence"],
                            "entry_slot": pending_entry["trigger_slot"],
                            "entry_signature": pending_entry["entry_signature"],
                            "entry_fill_sequence": event["sequence"],
                            "entry_fill_slot": event["slot"],
                            "entry_fill_signature": event["signature"],
                            "entry_delay_seconds": now - pending_entry["trigger_at"],
                            "entry_buy_sol": pending_entry["entry_buy_sol"],
                            "status": "entered",
                        })
                        pending_entry = None
                    except ValueError as exc:
                        reason = str(exc)
                        skipped[reason] += 1
                        candidate_ledger.append({
                            "mint": mint, "symbol": pending_entry["symbol"],
                            "entry_sequence": pending_entry["entry_sequence"],
                            "status": "skipped", "reason": reason,
                        })
                        pending_entry = None

        # Candidate decision occurs on its recorded execution transaction.
        candidate = candidate_by_seq.get(event["sequence"])
        if candidate is not None:
            if position is not None or pending_entry is not None:
                reason = "wallet_position_open" if position is not None else "entry_already_pending"
                skipped[reason] += 1
                candidate_ledger.append({
                    "mint": candidate["mint"], "symbol": candidate.get("symbol"),
                    "entry_sequence": candidate["entry_sequence"],
                    "status": "skipped", "reason": reason,
                })
            else:
                launch = launches.get(mint, {})
                if launch.get("is_cashback_enabled"):
                    skipped["unsupported_cashback_launch"] += 1
                    candidate_ledger.append({
                        "mint": mint, "symbol": candidate.get("symbol"),
                        "entry_sequence": event["sequence"],
                        "status": "skipped", "reason": "unsupported_cashback_launch",
                    })
                else:
                    pending_entry = {
                        "mint": mint, "symbol": candidate.get("symbol"),
                        "entry_sequence": event["sequence"],
                        "entry_signature": event["signature"],
                        "entry_buy_sol": float(candidate.get("entry_buy_sol") or 0.0),
                        "trigger_slot": event["slot"],
                        "trigger_at": now,
                        "not_before": now + delay_seconds,
                        "expires_at": now + delay_seconds + entry_timeout_seconds,
                        "last_observed_event": final_event,
                        "max_formula_error": 0.0,
                    }

        equity = _equity(cash, position, sol_usd)
        if equity is None and position is not None and not position.get("terminal_status"):
            position["terminal_status"] = "executable_mark_invalid"
            position["path_error"] = {
                "reason": "executable_mark_invalid",
                "sequence": event["sequence"],
                "slot": event["slot"],
                "signature": event["signature"],
                "observed_at": now,
            }
        if equity is not None:
            peak_equity = max(peak_equity, equity)
            max_dd = max(max_dd, _drawdown(peak_equity, equity))
        drawdown = _drawdown(peak_equity, equity) if equity is not None else None
        equity_ledger.append({
            "sequence": event["sequence"], "observed_at": now,
            "cash_usd": cash, "equity_usd": equity,
            "drawdown_usd": drawdown,
            "open_mint": position["mint"] if position else None,
        })

    if pending_entry is not None:
        skipped["no_later_slot_entry_fill_before_capture_end"] += 1
        candidate_ledger.append({
            "mint": pending_entry["mint"], "symbol": pending_entry["symbol"],
            "entry_sequence": pending_entry["entry_sequence"],
            "status": "unfilled", "reason": "no_later_slot_entry_fill_before_capture_end",
        })

    open_position = None
    if position is not None:
        status = position.get("terminal_status") or (
            "exit_unfilled_capture_end" if pending_exit else "open_at_capture_end"
        )
        mark_value = None
        try:
            mark_value = _liquidation(
                position["curve_state"], position["tokens_raw"],
                position["last_event"], sol_usd,
            )["proceeds_usd"]
        except (ValueError, ZeroDivisionError):
            pass
        open_position = {
            "mint": position["mint"], "symbol": position["symbol"],
            "entry_sequence": position["entry_sequence"],
            "entry_fill_sequence": position["entry_fill_sequence"],
            "status": status,
            "pending_exit_reason": pending_exit["reason"] if pending_exit else None,
            "last_valid_executable_liquidation_usd": mark_value,
            "mark_valuation_status": "stale_last_valid_value_not_current" if position.get("terminal_status") else "last_observed_executable_value",
            "path_error": position.get("path_error"),
            "cash_committed_usd": stake_usd,
            "no_forced_liquidation": True,
        }

    pnls = [float(t["pnl_usd"]) for t in trades_ledger]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    gross_loss = abs(sum(losses))
    summary = {
        "run": run_label,
        "source_complete": source_complete,
        "source_observation_warning": None if source_complete else "Source capture incomplete; interpret as partial-session evidence.",
        "candidate_count": len(candidates),
        "entries_filled": sum(1 for row in candidate_ledger if row["status"] == "entered"),
        "candidate_skips": dict(skipped),
        "closed_trades": len(trades_ledger),
        "wins": len(wins), "losses": len(losses),
        "win_rate": len(wins) / len(pnls) if pnls else None,
        "net_realized_pnl_usd": round(sum(pnls), 6),
        "gross_profit_usd": round(sum(wins), 6),
        "gross_loss_usd": round(gross_loss, 6),
        "profit_factor": round(sum(wins) / gross_loss, 6) if gross_loss else None,
        "average_trade_pnl_usd": round(sum(pnls) / len(pnls), 6) if pnls else None,
        "median_trade_pnl_usd": round(sorted(pnls)[len(pnls)//2], 6) if len(pnls) % 2 else (
            round((sorted(pnls)[len(pnls)//2-1] + sorted(pnls)[len(pnls)//2]) / 2, 6) if pnls else None
        ),
        "max_drawdown_usd": round(max_dd, 6),
        "ending_cash_usd": round(cash, 6),
        "ending_equity_usd": (round(_equity(cash, position, sol_usd), 6)
                              if _equity(cash, position, sol_usd) is not None else None),
        "ending_equity_status": ("unavailable_due_to_invalid_curve_path"
                                 if position is not None and position.get("terminal_status")
                                 else "marked_to_last_executable_quote"),
        "max_drawdown_status": ("through_last_valid_curve_state_only"
                                if position is not None and position.get("terminal_status")
                                else "full_observed_session"),
        "longest_loss_streak": _longest_loss_streak(pnls),
        "open_position_at_capture_end": open_position,
        "max_observed_formula_relative_error": max_path_error,
        "assumptions": {
            "wallet_usd": wallet_usd, "stake_usd": stake_usd, "sol_usd": sol_usd,
            "round_trip_gas_usd": gas_usd, "response_delay_seconds": delay_seconds,
            "entry_order_timeout_seconds_after_delay": entry_timeout_seconds,
            "strict_later_slot_complete_transaction": True,
            "take_profit_executable_liquidation_return": take_profit_pct,
            "stop_loss_executable_liquidation_return": stop_loss_pct,
            "max_hold_seconds": max_hold_seconds,
            "one_open_position": True,
        },
    }
    return {
        "summary": summary,
        "trades": trades_ledger,
        "candidates": candidate_ledger,
        "equity_curve": equity_ledger,
    }


def _longest_loss_streak(pnls: list[float]) -> int:
    longest = current = 0
    for pnl in pnls:
        if pnl <= 0:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest


def build_event_simulation(data_dirs: dict[str, str], out_dir: str, **kwargs) -> dict:
    """Run each observation independently, then report a pooled (not continuous-wallet) total."""
    # Keep report metadata aligned with the exact candidate inputs passed to each session.
    candidate_file = kwargs.get("candidate_file", "sniper_v2_trades_sniper.jsonl")
    min_entry_buy_sol = kwargs.get("min_entry_buy_sol", 1.0)
    results = {}
    for label, data_dir in data_dirs.items():
        results[label] = simulate_dataset(
            data_dir, run_label=label, source_complete=(label != "run15"), **kwargs
        )
    all_trades = [trade for result in results.values() for trade in result["trades"]]
    pnls = [float(t["pnl_usd"]) for t in all_trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    gross_loss = abs(sum(losses))
    combined = {
        "interpretation": "Pooled trade outcomes across separate sessions; not one continuous wallet simulation.",
        "closed_trades": len(pnls), "wins": len(wins), "losses": len(losses),
        "win_rate": len(wins) / len(pnls) if pnls else None,
        "net_realized_pnl_usd": round(sum(pnls), 6),
        "gross_profit_usd": round(sum(wins), 6),
        "gross_loss_usd": round(gross_loss, 6),
        "profit_factor": round(sum(wins) / gross_loss, 6) if gross_loss else None,
    }
    report = {
        "model": "event-driven executable-value single-wallet historical replay",
        "research_only": True,
        "candidate_source": {
            "file": candidate_file,
            "minimum_entry_buy_sol": min_entry_buy_sol,
        },
        "sessions": {label: result["summary"] for label, result in results.items()},
        "pooled_sessions": combined,
        "method": [
            f"Use candidate records from {candidate_file}; minimum execution-transaction buy volume gate is {min_entry_buy_sol!r} SOL. Candidate generation is unchanged by this replay.",
            "Merge candidate-mint transaction streams using recorded global observation_sequence and observed_at_epoch, not guessed timestamp ordering; reject timestamp or slot regressions against the sequence.",
            "Wait the configured response delay, then require a complete transaction in a strictly later slot for entry and exit; cancel an unfilled entry after the configured order timeout.",
            "Buy after the final event of the eligible entry transaction using exact integer Pump curve quotes and observed entry fee rates.",
            "After entry, replay every complete transaction on that mint against counterfactual reserves; quote executable full-position liquidation after each transaction.",
            "Trigger take-profit and stop-loss on executable liquidation proceeds relative to the fixed stake; trigger the 30-second timer from the actual entry fill callback time.",
            "After an exit trigger, wait the response delay and fill only after the first eligible later-slot complete transaction. Market events continue to move the curve during the delay.",
            "One $10 wallet, one $1 position maximum, no overlapping positions. Candidates arriving while occupied or entry-pending are recorded as skipped.",
            "Deduct the fixed round-trip gas assumption only when an exit fills. Do not force liquidation at capture end.",
            "Run 15 is explicitly incomplete. The pooled total aggregates closed trade outcomes across independent session simulations; it is not a continuous wallet equity curve.",
        ],
        "limitations": [
            "This is a historical execution proxy, not a signed transaction or confirmed leader-inclusion simulation.",
            "The 500ms delay and 3-second post-delay entry-order expiry are model assumptions; the data contains observed callback times but no measured end-to-end signing, RPC submission, leader inclusion or confirmation latency.",
            "Actual priority-fee competition, failed submissions, transaction landing probability, rent/account creation costs and SOL/USD movement are not fully modeled.",
            "Only the 90 selected candidate-mint tape streams are merged for wallet scheduling. Other non-candidate mints cannot change the candidate-mint curve, but omitted global events mean this is not a complete chain replay.",
            "Run 15 is an incomplete source capture and must not be treated as a full session.",
            "A curve path with reserve discontinuity, unsupported cashback, curve completion or invalid quote is not silently liquidated; once a path is invalid, current executable equity is unavailable rather than carrying a stale quote forward.",
        ],
        "results": results,
    }
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "sniper_event_driven_executable_simulation.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    _write_reports(report, out_dir)
    return report


def _write_reports(report: dict, out_dir: str) -> None:
    for label, result in report["results"].items():
        for name, rows in (("trades", result["trades"]), ("candidates", result["candidates"]),
                           ("equity", result["equity_curve"])):
            path = os.path.join(out_dir, f"sniper_event_sim_{label}_{name}.csv")
            if not rows:
                with open(path, "w", newline="", encoding="utf-8") as f:
                    f.write("")
                continue
            keys = list(dict.fromkeys(k for row in rows for k in row))
            with open(path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(rows)

    lines = [
        "# Sniper event-driven executable-value simulation", "",
        "> Research-only historical replay. Not a live-fill guarantee.", "",
        "| Session | Candidates | Entries filled | Closed | W/L | Win rate | Net realized | PF | Max DD | End cash | End equity |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for label, summary in report["sessions"].items():
        wr = "n/a" if summary["win_rate"] is None else f"{summary['win_rate']*100:.1f}%"
        pf = "n/a" if summary["profit_factor"] is None else f"{summary['profit_factor']:.2f}"
        equity_text = "n/a (invalid path)" if summary["ending_equity_usd"] is None else f"${summary['ending_equity_usd']:.4f}"
        dd_text = f"${summary['max_drawdown_usd']:.4f}" + ("*" if summary["max_drawdown_status"] != "full_observed_session" else "")
        lines.append(
            f"| {label} | {summary['candidate_count']} | {summary['entries_filled']} | "
            f"{summary['closed_trades']} | {summary['wins']}/{summary['losses']} | {wr} | "
            f"${summary['net_realized_pnl_usd']:.4f} | {pf} | "
            f"{dd_text} | ${summary['ending_cash_usd']:.4f} | "
            f"{equity_text} |"
        )
    pooled = report["pooled_sessions"]
    lines += [
        "", "* Max drawdown marked with * is measured only through the last valid curve state; ending equity is unavailable after a reserve-path failure. The last valid liquidation quote is retained for diagnosis but is not treated as current.",
        "", "## Pooled session outcomes", "",
        f"- Closed trades: {pooled['closed_trades']} ({pooled['wins']} wins / {pooled['losses']} losses)",
        f"- Net realized P&L: ${pooled['net_realized_pnl_usd']:.6f}",
        f"- Profit factor: {pooled['profit_factor']}",
        f"- Interpretation: {pooled['interpretation']}",
        "", "## Method", "",
    ]
    lines.extend(f"- {item}" for item in report["method"])
    lines += ["", "## Limitations", ""]
    lines.extend(f"- {item}" for item in report["limitations"])
    with open(os.path.join(out_dir, "sniper_event_driven_executable_simulation.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
