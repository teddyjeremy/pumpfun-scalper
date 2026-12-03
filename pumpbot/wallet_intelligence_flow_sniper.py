"""Single-engine wallet-intelligence flow sniper gates (paper/research only).

This module deliberately separates persistent, matured wallet evidence from the
current transaction. Unknown wallets are neutral; a single losing outcome never
blacklists an address. It does not sign or submit transactions.
"""
from __future__ import annotations

import json
import math
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .curve_replay import quote_buy_exact_quote_in, quote_sell_exact_tokens


@dataclass(frozen=True)
class WalletProfile:
    wallet: str
    matured_outcomes: int
    wins: int
    losses: int
    mean_return: float
    shrunk_return: float
    confidence: float
    classification: str


class WalletIntelligence:
    """SQLite-backed global wallet ledger; outcomes become visible only at maturity."""

    def __init__(self, path: str | Path, *, min_outcomes: int = 5,
                 shrinkage_n: int = 5, negative_streak_required: int = 3):
        if min_outcomes < 1 or shrinkage_n < 1 or negative_streak_required < 2:
            raise ValueError("invalid wallet-intelligence configuration")
        self.path = str(path)
        self.min_outcomes = min_outcomes
        self.shrinkage_n = shrinkage_n
        self.negative_streak_required = negative_streak_required
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS wallet_outcomes (
                wallet TEXT NOT NULL, mint TEXT NOT NULL, horizon_s INTEGER NOT NULL,
                entry_ts REAL NOT NULL, matured_ts REAL NOT NULL, return REAL NOT NULL,
                PRIMARY KEY(wallet, mint, horizon_s))""")
            db.execute("""CREATE TABLE IF NOT EXISTS wallet_activity (
                wallet TEXT PRIMARY KEY, first_seen REAL NOT NULL, last_seen REAL NOT NULL,
                events INTEGER NOT NULL DEFAULT 0, mints_json TEXT NOT NULL DEFAULT '[]')""")
            db.execute("CREATE INDEX IF NOT EXISTS wallet_outcomes_lookup ON wallet_outcomes(wallet, horizon_s, matured_ts)")

    def _connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def observe_wallets(self, wallets: Iterable[str], mint: str, timestamp: float):
        """Persist identity/activity without assigning skill to immature observations."""
        if not mint or not math.isfinite(float(timestamp)):
            raise ValueError("mint and finite timestamp required")
        with self._connect() as db:
            for wallet in set(str(w) for w in wallets if w):
                row = db.execute("SELECT first_seen,last_seen,events,mints_json FROM wallet_activity WHERE wallet=?", (wallet,)).fetchone()
                if row:
                    mints = set(json.loads(row[3])); mints.add(mint)
                    db.execute("UPDATE wallet_activity SET last_seen=?,events=?,mints_json=? WHERE wallet=?",
                               (timestamp, row[2] + 1, json.dumps(sorted(mints)), wallet))
                else:
                    db.execute("INSERT INTO wallet_activity(wallet,first_seen,last_seen,events,mints_json) VALUES(?,?,?,?,?)",
                               (wallet, timestamp, timestamp, 1, json.dumps([mint])))

    def add_matured_outcome(self, wallet: str, mint: str, *, horizon_s: int,
                            entry_ts: float, matured_ts: float, return_pct: float) -> bool:
        """Insert only a genuinely matured mark outcome; duplicate key is ignored."""
        values = (entry_ts, matured_ts, return_pct)
        if not wallet or not mint or horizon_s not in (60, 120):
            raise ValueError("wallet, mint and supported horizon required")
        if not all(math.isfinite(float(v)) for v in values) or matured_ts < entry_ts + horizon_s:
            raise ValueError("outcome has not matured or contains invalid numbers")
        with self._connect() as db:
            cur = db.execute("""INSERT OR IGNORE INTO wallet_outcomes
                (wallet,mint,horizon_s,entry_ts,matured_ts,return) VALUES(?,?,?,?,?,?)""",
                (wallet, mint, horizon_s, entry_ts, matured_ts, max(-0.5, min(1.0, return_pct))))
            return cur.rowcount == 1

    def profile(self, wallet: str, *, as_of: float | None = None) -> WalletProfile:
        """Return only outcomes matured by as_of, preventing future leakage."""
        cutoff = time.time() if as_of is None else float(as_of)
        with self._connect() as db:
            rows = db.execute("""SELECT return FROM wallet_outcomes
                WHERE wallet=? AND horizon_s=60 AND matured_ts<=? ORDER BY matured_ts""",
                (wallet, cutoff)).fetchall()
            activity = db.execute("SELECT events FROM wallet_activity WHERE wallet=?", (wallet,)).fetchone()
        values = [float(x[0]) for x in rows]
        n = len(values)
        mean = sum(values) / n if n else 0.0
        shrunk = n / (n + self.shrinkage_n) * mean if n else 0.0
        wins, losses = sum(x > 0 for x in values), sum(x < 0 for x in values)
        confidence = n / (n + self.shrinkage_n)
        if activity and int(activity[0]) >= 100:
            classification = "high_frequency"
        elif n < self.min_outcomes:
            classification = "unknown"
        elif shrunk >= 0.03 and wins / n >= 0.55:
            classification = "positive"
        elif shrunk <= -0.03 and losses / n >= 0.55:
            classification = "negative"
        else:
            classification = "neutral"
        return WalletProfile(wallet, n, wins, losses, mean, shrunk, confidence, classification)

    def cohort_flow(self, wallet_buy_sol: dict[str, float], *, as_of: float) -> dict:
        """Aggregate current buy flow by historical cohort using only matured outcomes."""
        positive = negative = unknown = 0.0
        profiles = {}
        for wallet, amount in wallet_buy_sol.items():
            profile = self.profile(wallet, as_of=as_of)
            profiles[wallet] = profile
            if profile.classification == "positive":
                positive += float(amount)
            elif profile.classification == "negative":
                negative += float(amount)
            else:
                unknown += float(amount)
        return {"positive_buy_sol": positive, "negative_buy_sol": negative,
                "unknown_buy_sol": unknown, "profiles": profiles}


class WalletIntelligenceFlowSniper:
    """One chronological signal -> confirmation -> execution decision engine."""

    def __init__(self, wallet_intel: WalletIntelligence, *, min_reserve_sol: float,
                 stake_sol: float, signal_window_s: int = 3, min_confirmation_buy_sol: float = 0.5,
                 min_confirmation_move: float = 0.05, min_execution_buy_sol: float = 1.0):
        if (not math.isfinite(min_reserve_sol) or min_reserve_sol <= 0
                or not math.isfinite(stake_sol) or stake_sol <= 0):
            raise ValueError("min_reserve_sol and stake_sol must be positive")
        self.wallets = wallet_intel
        self.min_reserve_sol = min_reserve_sol
        self.stake_sol = stake_sol
        self.signal_window_s = signal_window_s
        self.min_confirmation_buy_sol = min_confirmation_buy_sol
        self.min_confirmation_move = min_confirmation_move
        self.min_execution_buy_sol = min_execution_buy_sol
        self.pending: dict[str, dict] = {}
        self.position: dict | None = None

    def _curve_ok(self, tx: dict) -> tuple[bool, str]:
        vsol = int(tx.get("final_virtual_sol_reserves_raw") or 0)
        vtoken = int(tx.get("final_virtual_token_reserves_raw") or 0)
        if vsol <= 0 or vtoken <= 0:
            return False, "curve_reserves_missing"
        if vsol / 1e9 < self.min_reserve_sol:
            return False, "curve_reserve_depth_below_minimum"
        return True, "ok"

    def _wallet_gate(self, tx: dict) -> tuple[bool, dict]:
        flow = self.wallets.cohort_flow(tx.get("wallet_buy_sol") or {},
                                        as_of=float(tx["timestamp"]))
        # Unknown history stays neutral. Positive cohort must be net supportive;
        # do not reject a launch merely because its buyers are new.
        known_positive = flow["positive_buy_sol"] > 0
        known_negative = flow["negative_buy_sol"] > flow["positive_buy_sol"]
        accepted = not known_negative and (not known_positive or
                    flow["positive_buy_sol"] > flow["negative_buy_sol"])
        return accepted, {k: round(v, 9) for k, v in flow.items()
                          if k.endswith("_buy_sol")}

    def on_transaction(self, tx: dict) -> dict:
        """Consume one complete transaction summary in canonical slot order."""
        mint = str(tx.get("mint") or "")
        if not mint or not tx.get("signature") or int(tx.get("slot") or 0) <= 0:
            return {"decision": "reject", "reason": "invalid_transaction_identity"}
        timestamp = float(tx.get("timestamp") or 0)
        if timestamp <= 0:
            return {"decision": "reject", "reason": "invalid_timestamp"}
        buyers = set(tx.get("buyer_wallets") or [])
        self.wallets.observe_wallets(buyers, mint, timestamp)
        curve_ok, curve_reason = self._curve_ok(tx)
        if not curve_ok:
            return {"decision": "reject", "reason": curve_reason}
        if tx.get("creator_sell"):
            self.pending.pop(mint, None)
            return {"decision": "reject", "reason": "creator_selling"}
        if float(tx.get("net_buy_sol") or 0) <= 0:
            self.pending.pop(mint, None)
            return {"decision": "reject", "reason": "non_positive_net_flow"}

        pending = self.pending.get(mint)
        if pending is None:
            if len(buyers) < 2:
                return {"decision": "reject", "reason": "fewer_than_two_independent_buyers"}
            wallet_ok, cohort = self._wallet_gate(tx)
            if not wallet_ok:
                return {"decision": "reject", "reason": "negative_wallet_cohort_dominates", **cohort}
            self.pending[mint] = {"stage": "signal", "timestamp": timestamp,
                                  "slot": int(tx["slot"]), "signature": tx["signature"],
                                  "price": float(tx.get("final_price_sol") or 0)}
            return {"decision": "signal", "reason": "multi_buyer_positive_flow",
                    "wallet_cohorts": cohort}

        elapsed = timestamp - (pending.get("confirmation_timestamp") if pending["stage"] == "confirmed" else pending["timestamp"])
        if elapsed < 0 or elapsed > self.signal_window_s:
            self.pending.pop(mint, None)
            return {"decision": "reject", "reason": "confirmation_window_expired"}
        if int(tx["slot"]) <= (pending.get("confirmation_slot") if pending["stage"] == "confirmed" else pending["slot"]):
            return {"decision": "wait", "reason": "confirmation_not_in_later_slot"}
        if pending["stage"] == "signal":
            move = float(tx.get("intra_transaction_price_move") or 0)
            if (len(buyers) < 2 or float(tx.get("buy_sol") or 0) < self.min_confirmation_buy_sol
                    or move < self.min_confirmation_move):
                self.pending.pop(mint, None)
                return {"decision": "reject", "reason": "confirmation_quality_failed"}
            pending.update(stage="confirmed", confirmation_timestamp=timestamp,
                           confirmation_slot=int(tx["slot"]), confirmation_signature=tx["signature"])
            return {"decision": "confirmed", "reason": "confirmation_passed"}
        if float(tx.get("buy_sol") or 0) < self.min_execution_buy_sol or not int(tx.get("buy_count") or 0):
            self.pending.pop(mint, None)
            return {"decision": "reject", "reason": "execution_flow_failed"}
        if self.position is not None:
            self.pending.pop(mint, None)
            return {"decision": "reject", "reason": "portfolio_position_open"}
        self.pending.pop(mint, None)
        entry_quote = quote_buy_exact_quote_in(
            int(round(self.stake_sol * 1_000_000_000)),
            int(tx["final_virtual_sol_reserves_raw"]),
            int(tx["final_virtual_token_reserves_raw"]),
            int(tx.get("fee_bps") or 0),
            int(tx.get("creator_fee_bps") or 0),
        )
        self.position = {"mint": mint, "signal_signature": pending["signature"],
                         "confirmation_signature": pending.get("confirmation_signature"),
                         "execution_signature": tx["signature"],
                         "execution_slot": int(tx["slot"]), "entry_quote": entry_quote, "status": "paper_entry_candidate"}
        return {"decision": "paper_entry_candidate", "reason": "all_entry_gates_passed",
                "mint": mint, "execution_signature": tx["signature"],
                "execution_slot": int(tx["slot"]), "entry_quote": entry_quote, "curve": {
                    "virtual_sol_reserves_raw": tx.get("final_virtual_sol_reserves_raw"),
                    "virtual_token_reserves_raw": tx.get("final_virtual_token_reserves_raw"),
                    "fee_bps": tx.get("fee_bps"), "creator_fee_bps": tx.get("creator_fee_bps")}}


class WalletIntelligencePaperRunner:
    """Delayed, exact-curve, persistent paper execution around the single decision engine.

    Entry and exit fills require both a 500ms observation-time delay and a
    strictly later complete Solana slot. Positions are never force-liquidated
    from stale marks when no eligible transaction arrives.
    """
    def __init__(self, engine: WalletIntelligenceFlowSniper, state_path: str | Path,
                 *, execution_delay_s: float = 0.5, take_profit: float = 0.20,
                 stop_loss: float = 0.12, max_hold_s: float = 30.0,
                 gas_sol: float = 0.0):
        if execution_delay_s < 0 or not 0 < stop_loss < 1 or take_profit <= 0 or max_hold_s <= 0:
            raise ValueError("invalid paper execution configuration")
        self.engine = engine
        self.state_path = str(state_path)
        Path(self.state_path).parent.mkdir(parents=True, exist_ok=True)
        self.execution_delay_s = float(execution_delay_s)
        self.take_profit = float(take_profit)
        self.stop_loss = float(stop_loss)
        self.max_hold_s = float(max_hold_s)
        self.gas_sol = max(0.0, float(gas_sol))
        self.pending_entry: dict | None = None
        self.position: dict | None = None
        self.pending_exit: dict | None = None
        with self.engine.wallets._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS wallet_paper_state (
                id INTEGER PRIMARY KEY CHECK(id=1), state_json TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS wallet_first_buys (
                wallet TEXT NOT NULL, mint TEXT NOT NULL, entry_ts REAL NOT NULL,
                entry_price REAL NOT NULL, matured_60 INTEGER NOT NULL DEFAULT 0,
                matured_120 INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(wallet,mint))""")
            row = db.execute("SELECT state_json FROM wallet_paper_state WHERE id=1").fetchone()
            if row:
                saved = json.loads(row[0])
                self.pending_entry = saved.get("pending_entry")
                self.position = saved.get("position")
                self.pending_exit = saved.get("pending_exit")
                self.engine.pending = saved.get("engine_pending") or {}
                self.engine.position = saved.get("engine_position")

    def _save(self):
        state = json.dumps({
            "pending_entry": self.pending_entry, "position": self.position,
            "pending_exit": self.pending_exit, "engine_pending": self.engine.pending,
            "engine_position": self.engine.position,
        }, sort_keys=True)
        with self.engine.wallets._connect() as db:
            db.execute("""INSERT INTO wallet_paper_state(id,state_json) VALUES(1,?)
                ON CONFLICT(id) DO UPDATE SET state_json=excluded.state_json""", (state,))

    def _wallet_observations(self, tx: dict):
        mint = str(tx.get("mint") or "")
        ts = float(tx.get("timestamp") or 0)
        price = float(tx.get("final_price_sol") or 0)
        buys = tx.get("wallet_buy_sol") or {}
        wallets = [str(w) for w in buys if w]
        if mint and ts > 0:
            self.engine.wallets.observe_wallets(wallets, mint, ts)
            if price > 0:
                with self.engine.wallets._connect() as db:
                    for wallet in wallets:
                        db.execute("""INSERT OR IGNORE INTO wallet_first_buys
                            (wallet,mint,entry_ts,entry_price) VALUES(?,?,?,?)""",
                            (wallet, mint, ts, price))
                    rows = db.execute("""SELECT wallet,mint,entry_ts,entry_price,matured_60,matured_120
                        FROM wallet_first_buys WHERE mint=?""", (mint,)).fetchall()
                for wallet, token_mint, entry_ts, entry_price, done60, done120 in rows:
                    for horizon, done in ((60, done60), (120, done120)):
                        if not done and ts >= entry_ts + horizon:
                            self.engine.wallets.add_matured_outcome(
                                wallet, token_mint, horizon_s=horizon, entry_ts=entry_ts,
                                matured_ts=ts, return_pct=price / entry_price - 1.0)
                            with self.engine.wallets._connect() as db:
                                db.execute(f"UPDATE wallet_first_buys SET matured_{horizon}=1 WHERE wallet=? AND mint=?",
                                           (wallet, token_mint))

    @staticmethod
    def _curve(tx: dict):
        return (int(tx.get("final_virtual_sol_reserves_raw") or 0),
                int(tx.get("final_virtual_token_reserves_raw") or 0),
                int(tx.get("fee_bps") or 0), int(tx.get("creator_fee_bps") or 0))

    def _try_entry(self, tx: dict, now: float):
        p = self.pending_entry
        if not p or tx.get("mint") != p["mint"] or tx.get("signature") == p["trigger_signature"]:
            return None
        if int(tx.get("slot") or 0) <= p["trigger_slot"] or now < p["trigger_received_at"] + self.execution_delay_s:
            return {"decision": "waiting_delayed_later_slot_entry"}
        vsol, vtoken, fee, creator_fee = self._curve(tx)
        try:
            quote = quote_buy_exact_quote_in(p["stake_lamports"], vsol, vtoken, fee, creator_fee)
        except (ValueError, TypeError):
            self.pending_entry = None
            self.engine.position = None
            return {"decision": "paper_entry_rejected_invalid_curve_quote"}
        self.position = {
            "mint": p["mint"], "stake_lamports": p["stake_lamports"],
            "entry_tokens_raw": quote["tokens_out"], "entry_cost_lamports": quote["spendable_quote_in"],
            "entry_timestamp": float(tx["timestamp"]), "entry_received_at": now,
            "entry_slot": int(tx["slot"]), "entry_signature": tx["signature"],
            "signal_signature": p["signal_signature"],
            "confirmation_signature": p["confirmation_signature"],
            "trigger_signature": p["trigger_signature"], "entry_quote": quote,
            "status": "open_paper",
        }
        self.pending_entry = None
        self._save()
        return {"decision": "paper_entry_filled", "mint": self.position["mint"],
                "entry_signature": tx["signature"], "entry_slot": int(tx["slot"]), "entry_quote": quote}

    def _sell_quote(self, tx: dict):
        p = self.position
        vsol, vtoken, fee, creator_fee = self._curve(tx)
        if not p or min(vsol, vtoken, p["entry_tokens_raw"]) <= 0 or p["entry_tokens_raw"] >= vtoken:
            return None
        try:
            return quote_sell_exact_tokens(p["entry_tokens_raw"], vsol, vtoken, fee, creator_fee)
        except (ValueError, TypeError):
            return None

    def process(self, tx: dict, *, observed_at: float | None = None) -> dict:
        """Consume one complete canonical transaction; return an auditable paper decision."""
        now = float(observed_at if observed_at is not None else tx.get("observed_at_epoch") or time.time())
        self._wallet_observations(tx)
        if self.pending_entry:
            result = self._try_entry(tx, now)
            if result is not None:
                self._save()
                return result
        if self.pending_exit and self.position and tx.get("mint") == self.position["mint"]:
            trigger = self.pending_exit
            if (int(tx.get("slot") or 0) > trigger["trigger_slot"]
                    and now >= trigger["trigger_received_at"] + self.execution_delay_s):
                quote = self._sell_quote(tx)
                if quote:
                    p = self.position
                    net_pnl_lamports = quote["net_quote_out"] - p["entry_cost_lamports"] - int(self.gas_sol * 1e9)
                    result = {"decision": "paper_exit_filled", "mint": p["mint"],
                              "exit_signature": tx["signature"], "exit_slot": int(tx["slot"]),
                              "exit_quote": quote, "net_pnl_sol": net_pnl_lamports / 1e9,
                              "net_return": net_pnl_lamports / max(1, p["entry_cost_lamports"])}
                    self.position = None
                    self.pending_exit = None
                    self.engine.position = None
                    self._save()
                    return result
            self._save()
            return {"decision": "waiting_delayed_later_slot_exit"}
        if self.position:
            if tx.get("mint") != self.position["mint"] or tx.get("signature") == self.position["entry_signature"]:
                self._save()
                return {"decision": "position_open"}
            quote = self._sell_quote(tx)
            if quote:
                p = self.position
                net_return = (quote["net_quote_out"] - p["entry_cost_lamports"]
                              - int(self.gas_sol * 1e9)) / max(1, p["entry_cost_lamports"])
                held = float(tx["timestamp"]) - p["entry_timestamp"]
                reason = ("take_profit" if net_return >= self.take_profit else
                          "stop_loss" if net_return <= -self.stop_loss else
                          "time_cap" if held >= self.max_hold_s else None)
                if reason:
                    self.pending_exit = {"reason": reason, "trigger_signature": tx["signature"],
                                         "trigger_slot": int(tx["slot"]),
                                         "trigger_received_at": now}
                    self._save()
                    return {"decision": "exit_triggered_waiting_delay", "reason": reason,
                            "executable_net_return": net_return}
            self._save()
            return {"decision": "position_marked"}
        if self.pending_entry:
            self._save()
            return {"decision": "entry_pending"}
        result = self.engine.on_transaction(tx)
        if result.get("decision") == "paper_entry_candidate":
            self.pending_entry = {
                "mint": result["mint"], "stake_lamports": int(round(self.engine.stake_sol * 1e9)),
                "trigger_signature": tx["signature"], "trigger_slot": int(tx["slot"]),
                "trigger_received_at": now,
                "signal_signature": self.engine.position.get("signal_signature"),
                "confirmation_signature": self.engine.position.get("confirmation_signature"),
            }
            result = {"decision": "paper_entry_candidate_waiting_500ms_later_slot",
                      "mint": result["mint"], "trigger_signature": tx["signature"]}
        self._save()
        return result
