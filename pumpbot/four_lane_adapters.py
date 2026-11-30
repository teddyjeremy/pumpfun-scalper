"""Paper-only strategy adapters for the four isolated lanes.

These adapters consume per-mint transaction summaries produced by
``build_transaction_summaries`` and emit ``Intent`` objects for the
``FourLanePaperObserver`` / ``ForwardPaperExecutionCoordinator`` path.
They never sign or submit real transactions.

Lane definitions (research shortlist):
  A — multi-buyer cluster with one shared portfolio-level position constraint
  B — multi-buyer cluster with independent per-mint positions
  C — high-conviction confirmation (buyer count / volume / positive flow)
  D — multi-buyer portfolio with wallet-loss guard (locks a signal wallet after a loss)

State is held inside each adapter instance so signal → confirm → exit spans
multiple transactions. Position existence is still enforced by the virtual
wallet (one pending / one position per lane).
"""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable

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
        self.pending: dict[str, dict] = {}  # mint -> signal state
        self.entries: dict[str, dict] = {}  # mint -> entry record (for exits)
        self.locked_wallets: set[str] = set()

    def _maybe_exit(self, summary: dict) -> list[Intent]:
        mint = summary["mint"]
        entry = self.entries.get(mint)
        if not entry:
            return []
        price = summary.get("final_price_sol") or 0.0
        if not price or not entry.get("entry_price"):
            return []
        move = price / entry["entry_price"] - 1.0
        held = (summary.get("received_ms") or 0) - entry["entry_ms"]
        reason = None
        if move >= self.take_profit:
            reason = "take_profit"
        elif move <= -self.stop_loss:
            reason = "stop_loss"
        elif held >= self.max_hold_ms:
            reason = "time_cap"
        if reason is None:
            return []
        self.entries.pop(mint, None)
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
            )
        ]

    def _record_entry(self, summary: dict, signal_wallet: str | None):
        mint = summary["mint"]
        self.entries[mint] = {
            "entry_price": summary.get("final_price_sol") or summary.get("first_event_price_sol"),
            "entry_ms": summary["received_ms"],
            "signal_wallet": signal_wallet,
            "signature": summary["signature"],
        }


class LaneAAdapter(_BaseMultiBuyer):
    """Portfolio-level: at most one open position across all mints."""

    def __init__(self, **kwargs):
        super().__init__("A", **kwargs)
        self.open_mint: str | None = None

    def __call__(self, summary: dict) -> Iterable[Intent] | None:
        mint = summary.get("mint")
        if not mint:
            return None
        # Exit path first
        exits = self._maybe_exit(summary)
        if exits:
            if self.open_mint == mint:
                self.open_mint = None
            return exits

        if self.open_mint is not None:
            return None  # portfolio constraint

        buyers = summary.get("buyer_count") or 0
        if (buyers < self.min_buyers or
            (summary.get("buy_sol") or 0.0) < self.min_buy_sol or
            (summary.get("net_buy_sol") or 0.0) <= 0 or
            bool(summary.get("creator_sell"))):
            # Start or refresh pending signal
            if buyers >= 1 and summary.get("first_buyer_wallet"):
                self.pending[mint] = {
                    "signal_ms": summary["received_ms"],
                    "signal_wallet": summary.get("first_buyer_wallet"),
                    "buyers": set(summary.get("buyer_wallets") or []),
                }
            return None

        # Multi-buyer present in this transaction → signal entry
        signal_wallet = summary.get("first_buyer_wallet")
        if signal_wallet in self.locked_wallets:
            return None
        self.open_mint = mint
        self._record_entry(summary, signal_wallet)
        self.pending.pop(mint, None)
        return [
            Intent(
                "A",
                mint,
                "buy",
                summary["received_ms"],
                self.delay_ms,
                self.stake,
                trigger="multi_buyer_portfolio",
                expires_ms=self.expires_ms,
            )
        ]


class LaneBAdapter(_BaseMultiBuyer):
    """Independent per-mint positions."""

    def __init__(self, **kwargs):
        super().__init__("B", **kwargs)

    def __call__(self, summary: dict) -> Iterable[Intent] | None:
        mint = summary.get("mint")
        if not mint:
            return None
        exits = self._maybe_exit(summary)
        if exits:
            return exits

        if mint in self.entries:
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
        self.pending: dict[str, dict] = {}
        self.entries: dict[str, dict] = {}

    def __call__(self, summary: dict) -> Iterable[Intent] | None:
        mint = summary.get("mint")
        if not mint:
            return None
        # Exit
        entry = self.entries.get(mint)
        if entry:
            price = summary.get("final_price_sol") or 0.0
            if price and entry.get("entry_price"):
                move = price / entry["entry_price"] - 1.0
                held = (summary.get("received_ms") or 0) - entry["entry_ms"]
                reason = None
                if move >= self.take_profit:
                    reason = "take_profit"
                elif move <= -self.stop_loss:
                    reason = "stop_loss"
                elif held >= self.max_hold_ms:
                    reason = "time_cap"
                if reason:
                    self.entries.pop(mint, None)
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
                        )
                    ]
            return None

        buyers = summary.get("buyer_count") or 0
        buy_sol = summary.get("buy_sol") or 0.0
        net = summary.get("net_buy_sol") or 0.0
        move = summary.get("intra_transaction_price_move")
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
                    "signal_price": summary.get("final_price_sol"),
                }
            return None

        # Confirmation on a later transaction
        pending = self.pending[mint]
        if summary["received_ms"] - pending["signal_ms"] > self.confirm_ms:
            self.pending.pop(mint, None)
            return None
        if (
            buyers >= self.min_buyers
            and buy_sol >= self.min_buy_sol
            and net > 0
            and not creator_sell
            and move is not None
            and move >= self.min_move
        ):
            self.pending.pop(mint, None)
            self.entries[mint] = {
                "entry_price": summary.get("final_price_sol") or pending.get("signal_price"),
                "entry_ms": summary["received_ms"],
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
            price = summary.get("final_price_sol") or 0.0
            if price and entry.get("entry_price"):
                move = price / entry["entry_price"] - 1.0
                held = (summary.get("received_ms") or 0) - entry["entry_ms"]
                reason = None
                if move >= self.take_profit:
                    reason = "take_profit"
                elif move <= -self.stop_loss:
                    reason = "stop_loss"
                elif held >= self.max_hold_ms:
                    reason = "time_cap"
                if reason:
                    self.entries.pop(mint, None)
                    if self.open_mint == mint:
                        self.open_mint = None
                    if reason in ("stop_loss", "time_cap") and entry.get("signal_wallet"):
                        self.locked_wallets.add(entry["signal_wallet"])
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
                        )
                    ]
            return None

        if self.open_mint is not None:
            return None

        buyers = summary.get("buyer_count") or 0
        if buyers < self.min_buyers:
            if buyers >= 1 and summary.get("first_buyer_wallet"):
                self.pending[mint] = {
                    "signal_ms": summary["received_ms"],
                    "signal_wallet": summary.get("first_buyer_wallet"),
                    "buyers": set(summary.get("buyer_wallets") or []),
                }
            return None

        signal_wallet = summary.get("first_buyer_wallet")
        if signal_wallet in self.locked_wallets:
            return None
        self.open_mint = mint
        self._record_entry(summary, signal_wallet)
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
            )
        ]


def make_default_adapters(**kwargs) -> dict:
    """Factory for the four required lane adapters."""
    return {
        "A": LaneAAdapter(**kwargs),
        "B": LaneBAdapter(**kwargs),
        "C": LaneCAdapter(**kwargs),
        "D": LaneDAdapter(**kwargs),
    }
