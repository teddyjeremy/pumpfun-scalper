"""Paper-only strategy adapters for the four isolated lanes.

These adapters consume per-mint transaction summaries produced by
``build_transaction_summaries`` and emit ``Intent`` objects for the
``FourLanePaperObserver`` / ``ForwardPaperExecutionCoordinator`` path.
They never sign or submit real transactions.

Lane definitions (research shortlist):
  A — multi-buyer cluster with one shared portfolio-level position constraint
  B — multi-buyer cluster with a single funded position and per-mint candidate state
  C — high-conviction confirmation (buyer count / volume / positive flow)
  D — multi-buyer portfolio with wallet-loss guard (locks a signal wallet after a loss)

State is held inside each adapter instance so signal → confirm → exit spans
multiple transactions. Position existence is still enforced by the virtual
wallet (one pending / one position per lane).
"""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable
import math

from .live_exec_sim import Intent


# Defaults aligned with sniper.py research constants (overridable at construction).
DEFAULT_STAKE = 1.0
DEFAULT_DELAY_MS = 50  # minimum execution delay after signal receive
DEFAULT_EXPIRES_MS = 3000
DEFAULT_CONFIRM_MS = 3000
DEFAULT_TAKE_PROFIT = 0.20
DEFAULT_STOP_LOSS = 0.10
DEFAULT_MAX_HOLD_MS = 120_000
DEFAULT_MIN_BUYERS = 2
DEFAULT_MIN_BUY_SOL = 0.5


def _executable_net_return(summary: dict, entry: dict, gas_quote: float) -> float | None:
    """Estimate net liquidation return from current bonding-curve reserves.

    Entry cost/tokens come from the actual VirtualWallet buy fill. Exit value
    uses the same constant-product reserve quote, protocol fees and exit gas
    as VirtualWallet.event. Missing reserves fail closed for TP/SL decisions.
    """
    try:
        tokens = float(entry.get("tokens") or 0.0)
        cost = float(entry.get("cost_quote") or 0.0)
        quote_reserves = float(summary.get("final_virtual_sol_reserves_raw") or 0.0)
        token_reserves = float(summary.get("final_virtual_token_reserves_raw") or 0.0)
        fee_bps = max(0.0, float(summary.get("fee_bps") or 0.0) +
                      float(summary.get("creator_fee_bps") or 0.0))
        gas = float(gas_quote)
    except (TypeError, ValueError):
        return None
    values = (tokens, cost, quote_reserves, token_reserves, fee_bps, gas)
    if not all(math.isfinite(value) for value in values):
        return None
    if tokens <= 0 or cost <= 0 or quote_reserves <= 0 or token_reserves <= 0:
        return None
    if fee_bps >= 10_000 or gas < 0:
        return None
    tokens_raw = tokens * 1_000_000
    gross_lamports = quote_reserves * tokens_raw / (token_reserves + tokens_raw)
    gross_quote = gross_lamports / 1_000_000_000
    net_quote = gross_quote * (1.0 - fee_bps / 10_000.0) - gas
    return net_quote / cost - 1.0


class _BaseMultiBuyer:
    """Shared signal collection for multi-buyer lanes."""

    def __init__(
        self,
        lane: str,
        *,
        stake: float = DEFAULT_STAKE,
        delay_ms: int = DEFAULT_DELAY_MS,
        expires_ms: int = DEFAULT_EXPIRES_MS,
        confirm_ms: int = DEFAULT_CONFIRM_MS,
        take_profit: float = DEFAULT_TAKE_PROFIT,
        stop_loss: float = DEFAULT_STOP_LOSS,
        max_hold_ms: int = DEFAULT_MAX_HOLD_MS,
        min_buyers: int = DEFAULT_MIN_BUYERS,
        min_buy_sol: float = DEFAULT_MIN_BUY_SOL,
        gas_quote: float = 0.0,
    ):
        self.lane = lane
        self.stake = stake
        self.delay_ms = delay_ms
        self.expires_ms = expires_ms
        self.confirm_ms = confirm_ms
        self.take_profit = take_profit
        self.stop_loss = stop_loss
        self.max_hold_ms = max_hold_ms
        self.min_buyers = min_buyers
        self.min_buy_sol = min_buy_sol
        self.gas_quote = float(gas_quote)
        self.pending: dict[str, dict] = {}  # mint -> signal state
        self.entries: dict[str, dict] = {}  # mint -> entry record (for exits)
        self.locked_wallets: set[str] = set()

    def _maybe_exit(self, summary: dict) -> list[Intent]:
        mint = summary["mint"]
        entry = self.entries.get(mint)
        if not entry or entry.get("order_pending"):
            return []
        executable_return = _executable_net_return(summary, entry, self.gas_quote)
        held = (summary.get("received_ms") or 0) - entry["entry_ms"]
        reason = None
        if executable_return is not None and executable_return >= self.take_profit:
            reason = "take_profit_executable"
        elif executable_return is not None and executable_return <= -self.stop_loss:
            reason = "stop_loss_executable"
        elif held >= self.max_hold_ms:
            reason = "time_cap"
        if reason is None:
            return []
        return [
            Intent(
                self.lane,
                mint,
                "sell",
                summary["received_ms"],
                self.delay_ms,
                0.0,
                trigger=reason,
                expires_ms=self.expires_ms,
                created_slot=int(summary.get("slot") or 0),
            )
        ]

    def _record_entry(self, summary: dict, signal_wallet: str | None):
        mint = summary["mint"]
        self.entries[mint] = {
            "entry_price": summary.get("final_price_sol") or summary.get("first_event_price_sol"),
            "entry_ms": summary["received_ms"],
            "signal_wallet": signal_wallet,
            "signature": summary["signature"],
            "tokens": None,
            "cost_quote": None,
        }


class LaneAAdapter(_BaseMultiBuyer):
    """Experimental rolling-flow momentum sniper with one portfolio position.

    Unlike the original same-transaction cluster rule, this lane aggregates
    distinct non-creator buyers and net flow across a short receive-time window.
    The window is causal: only the current and preceding transactions are used.
    """

    def __init__(
        self,
        *,
        rolling_window_ms: int = 1000,
        rolling_min_buyers: int = 2,
        rolling_min_buy_sol: float = 0.10,
        rolling_min_net_buy_sol: float = 0.10,
        rolling_max_sell_ratio: float = 0.25,
        rolling_min_move: float = 0.08,
        rolling_max_move: float = 0.15,
        rolling_min_transactions: int = 2,
        rolling_max_launch_age_seconds: int = 30,
        reentry_cooldown_ms: int = 60_000,
        **kwargs,
    ):
        super().__init__("A", **kwargs)
        self.open_mint: str | None = None
        self.rolling_window_ms = int(rolling_window_ms)
        self.rolling_min_buyers = int(rolling_min_buyers)
        self.rolling_min_buy_sol = float(rolling_min_buy_sol)
        self.rolling_min_net_buy_sol = float(rolling_min_net_buy_sol)
        self.rolling_max_sell_ratio = float(rolling_max_sell_ratio)
        self.rolling_min_move = float(rolling_min_move)
        self.rolling_max_move = float(rolling_max_move)
        self.rolling_min_transactions = int(rolling_min_transactions)
        self.rolling_max_launch_age_seconds = int(rolling_max_launch_age_seconds)
        self.reentry_cooldown_ms = int(reentry_cooldown_ms)
        if (self.rolling_window_ms <= 0 or self.rolling_min_buyers < 1 or
            self.rolling_min_buy_sol < 0 or self.rolling_min_net_buy_sol < 0 or
            not 0 <= self.rolling_max_sell_ratio <= 1 or
            not 0 <= self.rolling_min_move <= self.rolling_max_move or
            self.rolling_min_transactions < 1 or self.rolling_max_launch_age_seconds < 0 or
            self.reentry_cooldown_ms < 0):
            raise ValueError("invalid rolling-flow strategy configuration")

    def __call__(self, summary: dict) -> Iterable[Intent] | None:
        mint = summary.get("mint")
        if not mint:
            return None

        received_ms = int(summary.get("received_ms") or 0)
        state = self.pending.get(mint)
        if not isinstance(state, dict) or not isinstance(state.get("window"), list):
            state = {"window": [], "last_trade_ms": 0, "buy_pending": False}
            self.pending[mint] = state

        current = {
            "received_ms": received_ms,
            "signature": str(summary.get("signature") or ""),
            "buyers": sorted({str(x) for x in (summary.get("buyer_wallets") or []) if x}),
            "buy_sol": float(summary.get("buy_sol") or 0.0),
            "sell_sol": float(summary.get("sell_sol") or 0.0),
            "net_buy_sol": float(summary.get("net_buy_sol") or 0.0),
            "creator_buy": bool(summary.get("creator_buy")),
            "creator_sell": bool(summary.get("creator_sell")),
            "first_price": float(summary.get("first_event_price_sol") or summary.get("final_price_sol") or 0.0),
            "final_price": float(summary.get("final_price_sol") or 0.0),
        }
        window = state["window"]
        if not window or window[-1].get("signature") != current["signature"]:
            window.append(current)
        cutoff = received_ms - self.rolling_window_ms
        state["window"] = [item for item in window if int(item.get("received_ms") or 0) >= cutoff]
        window = state["window"]

        # Keep collecting per-mint flow while another token occupies this lane.
        # This allows the lane to act on a still-valid rolling window after its
        # current position closes, without using future transactions.
        if self.open_mint == mint:
            if state.get("buy_pending"):
                return None
            exits = self._maybe_exit(summary)
            return exits or None
        if self.open_mint is not None or state.get("buy_pending"):
            return None

        last_trade_ms = int(state.get("last_trade_ms") or 0)
        if last_trade_ms and received_ms - last_trade_ms < self.reentry_cooldown_ms:
            return None
        launch_age = summary.get("t_plus")
        if launch_age is None or int(launch_age) > self.rolling_max_launch_age_seconds:
            return None
        if len(window) < self.rolling_min_transactions:
            return None

        buyers = set()
        gross_buy_sol = 0.0
        net_buy_sol = 0.0
        sell_sol = 0.0
        creator_buy = False
        creator_sell = False
        for item in window:
            buyers.update(item.get("buyers") or [])
            gross_buy_sol += float(item.get("buy_sol") or 0.0)
            net_buy_sol += float(item.get("net_buy_sol") or 0.0)
            sell_sol += float(item.get("sell_sol") or 0.0)
            creator_buy = creator_buy or bool(item.get("creator_buy"))
            creator_sell = creator_sell or bool(item.get("creator_sell"))

        first_price = next(
            (float(item.get("first_price") or item.get("final_price") or 0.0)
             for item in window if float(item.get("first_price") or item.get("final_price") or 0.0) > 0),
            0.0,
        )
        current_price = current["final_price"]
        move = current_price / first_price - 1.0 if first_price > 0 and current_price > 0 else None
        sell_ratio = sell_sol / gross_buy_sol if gross_buy_sol > 0 else float("inf")

        if (
            len(buyers) < self.rolling_min_buyers
            or gross_buy_sol < self.rolling_min_buy_sol
            or net_buy_sol < self.rolling_min_net_buy_sol
            or creator_buy
            or creator_sell
            or sell_ratio > self.rolling_max_sell_ratio
            or move is None
            or move < self.rolling_min_move
            or move > self.rolling_max_move
        ):
            return None

        signal_wallet = summary.get("first_buyer_wallet") or (sorted(buyers)[0] if buyers else None)
        state["buy_pending"] = True
        state["last_signal"] = {
            "received_ms": received_ms,
            "signature": current["signature"],
            "unique_buyers": len(buyers),
            "gross_buy_sol": round(gross_buy_sol, 9),
            "net_buy_sol": round(net_buy_sol, 9),
            "sell_ratio": round(sell_ratio, 6),
            "price_move": round(move, 6),
            "window_transactions": len(window),
        }
        self.open_mint = mint
        self._record_entry(summary, signal_wallet)
        return [
            Intent(
                "A",
                mint,
                "buy",
                received_ms,
                self.delay_ms,
                self.stake,
                trigger="rolling_flow_1s_2buyers_8to15pct",
                expires_ms=self.expires_ms,
                created_slot=int(summary.get("slot") or 0),
            )
        ]


class LaneBAdapter(_BaseMultiBuyer):
    """Per-mint candidate selection constrained by its single virtual wallet."""

    def __init__(self, **kwargs):
        super().__init__("B", **kwargs)

    def __call__(self, summary: dict) -> Iterable[Intent] | None:
        mint = summary.get("mint")
        if not mint:
            return None
        exits = self._maybe_exit(summary)
        if exits:
            return exits

        if self.entries:
            return None  # one funded position per lane wallet

        buyers = summary.get("buyer_count") or 0
        if (buyers < self.min_buyers or
            (summary.get("buy_sol") or 0.0) < self.min_buy_sol or
            (summary.get("net_buy_sol") or 0.0) <= 0 or
            bool(summary.get("creator_sell"))):
            if buyers >= 1 and summary.get("first_buyer_wallet"):
                self.pending[mint] = {
                    "signal_ms": summary["received_ms"],
                    "signal_wallet": summary.get("first_buyer_wallet"),
                    "buyers": set(summary.get("buyer_wallets") or []),
                }
            return None

        signal_wallet = summary.get("first_buyer_wallet")
        self._record_entry(summary, signal_wallet)
        self.pending.pop(mint, None)
        return [
            Intent(
                "B",
                mint,
                "buy",
                summary["received_ms"],
                self.delay_ms,
                self.stake,
                trigger="multi_buyer_independent",
                expires_ms=self.expires_ms,
                created_slot=int(summary.get("slot") or 0),
            )
        ]


class LaneCAdapter:
    """High-conviction confirmation style (simplified from HighConvictionConfirmationLane)."""

    def __init__(
        self,
        *,
        stake: float = DEFAULT_STAKE,
        delay_ms: int = DEFAULT_DELAY_MS,
        expires_ms: int = DEFAULT_EXPIRES_MS,
        confirm_ms: int = DEFAULT_CONFIRM_MS,
        take_profit: float = DEFAULT_TAKE_PROFIT,
        stop_loss: float = DEFAULT_STOP_LOSS,
        max_hold_ms: int = DEFAULT_MAX_HOLD_MS,
        min_buyers: int = DEFAULT_MIN_BUYERS,
        min_buy_sol: float = DEFAULT_MIN_BUY_SOL,
        min_move: float = 0.05,
        gas_quote: float = 0.0,
    ):
        self.lane = "C"
        self.stake = stake
        self.delay_ms = delay_ms
        self.expires_ms = expires_ms
        self.confirm_ms = confirm_ms
        self.take_profit = take_profit
        self.stop_loss = stop_loss
        self.max_hold_ms = max_hold_ms
        self.min_buyers = min_buyers
        self.min_buy_sol = min_buy_sol
        self.min_move = min_move
        self.gas_quote = float(gas_quote)
        self.pending: dict[str, dict] = {}
        self.entries: dict[str, dict] = {}

    def __call__(self, summary: dict) -> Iterable[Intent] | None:
        mint = summary.get("mint")
        if not mint:
            return None
        # Exit
        entry = self.entries.get(mint)
        if entry:
            if entry.get("order_pending"):
                return None
            executable_return = _executable_net_return(summary, entry, self.gas_quote)
            held = (summary.get("received_ms") or 0) - entry["entry_ms"]
            reason = None
            if executable_return is not None and executable_return >= self.take_profit:
                reason = "take_profit_executable"
            elif executable_return is not None and executable_return <= -self.stop_loss:
                reason = "stop_loss_executable"
            elif held >= self.max_hold_ms:
                reason = "time_cap"
                if reason:
                    return [
                        Intent(
                            "C",
                            mint,
                            "sell",
                            summary["received_ms"],
                            self.delay_ms,
                            0.0,
                            trigger=reason,
                            expires_ms=self.expires_ms,
                created_slot=int(summary.get("slot") or 0),
                        )
                    ]
            return None

        buyers = summary.get("buyer_count") or 0
        buy_sol = summary.get("buy_sol") or 0.0
        net = summary.get("net_buy_sol") or 0.0
        creator_sell = summary.get("creator_sell")

        # Signal: first multi-buyer with positive flow
        if mint not in self.pending:
            if (
                buyers >= self.min_buyers
                and buy_sol >= self.min_buy_sol
                and net > 0
                and not creator_sell
            ):
                self.pending[mint] = {
                    "signal_ms": summary["received_ms"],
                    "signal_slot": int(summary.get("slot") or 0),
                    "signal_price": summary.get("final_price_sol"),
                }
            return None

        # Confirmation on a later transaction
        pending = self.pending[mint]
        if summary["received_ms"] - pending["signal_ms"] > self.confirm_ms:
            self.pending.pop(mint, None)
            return None
        # Confirmation must be a genuinely later Solana slot. Measure the
        # move from the original signal price, not within-transaction movement
        # (which is normally zero for a single-event transaction).
        signal_slot = int(pending.get("signal_slot") or 0)
        current_slot = int(summary.get("slot") or 0)
        if current_slot <= signal_slot:
            return None
        signal_price = float(pending.get("signal_price") or 0.0)
        current_price = float(summary.get("final_price_sol") or 0.0)
        confirmation_move = (
            current_price / signal_price - 1.0
            if signal_price > 0 and current_price > 0 else None
        )
        if (
            buyers >= self.min_buyers
            and buy_sol >= self.min_buy_sol
            and net > 0
            and not creator_sell
            and confirmation_move is not None
            and confirmation_move >= self.min_move
        ):
            self.pending.pop(mint, None)
            self.entries[mint] = {
                "entry_price": summary.get("final_price_sol") or pending.get("signal_price"),
                "entry_ms": summary["received_ms"],
                "tokens": None,
                "cost_quote": None,
            }
            return [
                Intent(
                    "C",
                    mint,
                    "buy",
                    summary["received_ms"],
                    self.delay_ms,
                    self.stake,
                    trigger="high_conviction_confirm",
                    expires_ms=self.expires_ms,
                created_slot=int(summary.get("slot") or 0),
                )
            ]
        return None


class LaneDAdapter(LaneAAdapter):
    """Portfolio multi-buyer with wallet-loss guard: lock signal wallet after a losing exit."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.lane = "D"

    def __call__(self, summary: dict) -> Iterable[Intent] | None:
        # Re-use portfolio logic but tag as D and apply lock on losing exit
        mint = summary.get("mint")
        if not mint:
            return None
        entry = self.entries.get(mint)
        if entry:
            if entry.get("order_pending"):
                return None
            executable_return = _executable_net_return(summary, entry, self.gas_quote)
            held = (summary.get("received_ms") or 0) - entry["entry_ms"]
            reason = None
            if executable_return is not None and executable_return >= self.take_profit:
                reason = "take_profit_executable"
            elif executable_return is not None and executable_return <= -self.stop_loss:
                reason = "stop_loss_executable"
            elif held >= self.max_hold_ms:
                reason = "time_cap"
                if reason:
                    return [
                        Intent(
                            "D",
                            mint,
                            "sell",
                            summary["received_ms"],
                            self.delay_ms,
                            0.0,
                            trigger=reason,
                            expires_ms=self.expires_ms,
                created_slot=int(summary.get("slot") or 0),
                        )
                    ]
            return None

        if self.open_mint is not None:
            return None

        buyers = summary.get("buyer_count") or 0
        if (buyers < self.min_buyers or
            (summary.get("buy_sol") or 0.0) < self.min_buy_sol or
            (summary.get("net_buy_sol") or 0.0) <= 0 or
            bool(summary.get("creator_sell"))):
            if buyers >= 1 and summary.get("first_buyer_wallet"):
                self.pending[mint] = {
                    "signal_ms": summary["received_ms"],
                    "signal_wallet": summary.get("first_buyer_wallet"),
                    "buyers": set(summary.get("buyer_wallets") or []),
                }
            return None

        signal_wallet = summary.get("first_buyer_wallet")
        signal_wallets = sorted({
            str(wallet) for wallet in (summary.get("buyer_wallets") or []) if wallet
        })
        if signal_wallet and signal_wallet not in signal_wallets:
            signal_wallets.insert(0, str(signal_wallet))
        if not signal_wallets and signal_wallet:
            signal_wallets = [str(signal_wallet)]
        # A multi-buyer signal is rejected if any participating wallet has
        # already produced a losing exit. Checking only first_buyer_wallet
        # allowed a previously locked participant to re-enter through another
        # buyer's ordering position.
        if any(wallet in self.locked_wallets for wallet in signal_wallets):
            return None
        self.open_mint = mint
        self._record_entry(summary, signal_wallet or (signal_wallets[0] if signal_wallets else None))
        self.entries[mint]["signal_wallets"] = signal_wallets
        self.pending.pop(mint, None)
        return [
            Intent(
                "D",
                mint,
                "buy",
                summary["received_ms"],
                self.delay_ms,
                self.stake,
                trigger="multi_buyer_guard",
                expires_ms=self.expires_ms,
                created_slot=int(summary.get("slot") or 0),
            )
        ]


def make_default_adapters(*, lane_a_max_hold_ms: int | None = None, **kwargs) -> dict:
    """Factory for the four required lane adapters.

    Lane A may use a separately calibrated time cap while B/C/D retain the
    shared baseline configuration.
    """
    lane_a_kwargs = dict(kwargs)
    if lane_a_max_hold_ms is not None:
        lane_a_kwargs["max_hold_ms"] = lane_a_max_hold_ms
    return {
        "A": LaneAAdapter(**lane_a_kwargs),
        "B": LaneBAdapter(**kwargs),
        "C": LaneCAdapter(**kwargs),
        "D": LaneDAdapter(**kwargs),
    }
