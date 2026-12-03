"""Early-launch Pump.fun sniper research observer. Paper only; never signs or sends transactions."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import queue
import threading
import time
from dataclasses import dataclass, asdict

from .config import Config
from .events import SOL
from .feed import Feed
from .journal import Journal
from .transaction_intel import TransactionAwareLane, build_transaction_summaries
from .confirmation_lane import HighConvictionConfirmationLane
from .cluster_wallet_guard import ClusterPortfolioWalletGuard
from .latency_research import LatencyAwareWalletGuard
from .sniper_event_audit import Envelope, EventIntegrityAudit
from .forward_recovery import ForwardSlotRecovery
from .paper_lane_state import PaperLaneStateStore, snapshot_lane, restore_lane
from .four_lane_paper_observer import FourLanePaperObserver
from .four_lane_adapters import make_default_adapters
from .live_exec_sim import VirtualWallet
from .wallet_intelligence_flow_sniper import WalletIntelligence, WalletIntelligenceFlowSniper, WalletIntelligencePaperRunner

DISCOVERY_SECONDS = int(os.environ.get("SNIPER_DISCOVERY_SECONDS", "3600"))
TAIL_SECONDS = int(os.environ.get("SNIPER_TAIL_SECONDS", "600"))
STAKE_USD = float(os.environ.get("SNIPER_STAKE_USD", "1.00"))
START_WALLET_USD = float(os.environ.get("SNIPER_START_WALLET_USD", "10.00"))
# VirtualWallet quote reserves and balances are denominated in SOL, not USD.
SOL_USD = float(os.environ.get("SNIPER_SOL_USD", "0.0"))
if SOL_USD <= 0:
    raise ValueError("SNIPER_SOL_USD must be positive")
FOUR_LANE_STAKE_SOL = STAKE_USD / SOL_USD
FOUR_LANE_START_WALLET_SOL = START_WALLET_USD / SOL_USD
TAKE_PROFIT = float(os.environ.get("SNIPER_TAKE_PROFIT", "0.20"))
STOP_LOSS = float(os.environ.get("SNIPER_STOP_LOSS", "0.12"))
MAX_HOLD_SECONDS = int(os.environ.get("SNIPER_MAX_HOLD_SECONDS", "30"))
ENTRY_CONFIRM_SECONDS = int(os.environ.get("SNIPER_ENTRY_CONFIRM_SECONDS", "3"))
ENTRY_SLIPPAGE = float(os.environ.get("SNIPER_ENTRY_SLIPPAGE", "0.015"))
EXIT_SLIPPAGE = float(os.environ.get("SNIPER_EXIT_SLIPPAGE", "0.015"))
FEE_RATE = float(os.environ.get("SNIPER_FEE_RATE", "0.0125"))
ROUND_TRIP_GAS_USD = float(os.environ.get("SNIPER_GAS_USD", "0.0285"))
V2_CONFIRMATION_MIN_BUYERS = int(os.environ.get("SNIPER_V2_CONFIRMATION_MIN_BUYERS", "2"))
V2_CONFIRMATION_MIN_BUY_SOL = float(os.environ.get("SNIPER_V2_CONFIRMATION_MIN_BUY_SOL", "0.50"))
V2_CONFIRMATION_MIN_INTRA_MOVE = float(os.environ.get("SNIPER_V2_CONFIRMATION_MIN_INTRA_MOVE", "0.05"))
V3_TAKE_PROFIT = float(os.environ.get("SNIPER_V3_TAKE_PROFIT", "0.25"))
V3_MAX_ENTRY_AGE_SECONDS = int(os.environ.get("SNIPER_V3_MAX_ENTRY_AGE_SECONDS", "10"))
MAX_FEED_AGE_SECONDS = float(os.environ.get("SNIPER_MAX_FEED_AGE_SECONDS", "3.0"))
if MAX_FEED_AGE_SECONDS <= 0:
    raise ValueError("SNIPER_MAX_FEED_AGE_SECONDS must be positive")
ENTRY_WINDOW_SECONDS = float(os.environ.get("SNIPER_ENTRY_WINDOW_SECONDS", "30"))
if not 0 < ENTRY_WINDOW_SECONDS <= 600:
    raise ValueError("SNIPER_ENTRY_WINDOW_SECONDS must be between 0 and 600")


@dataclass
class Launch:
    mint: str
    created_at: int
    creator: str | None
    symbol: str
    name: str
    create_signature: str
    quote_mint: str = SOL
    is_mayhem_mode: bool = False
    is_cashback_enabled: bool = False
    first_buy_signature: str | None = None
    first_buy_timestamp: int | None = None
    entry_pending: bool = False
    entry_status: str = "watching"
    entry_price: float | None = None
    entry_timestamp: int | None = None
    entry_signature: str | None = None
    exit_status: str | None = None
    observed_trades: int = 0


class Sniper:
    """First-buy/early-block paper sniper with full launch tape capture."""

    def __init__(self, cfg: Config):
        if cfg.mode != "paper":
            raise ValueError("SNIPER is paper-only; MODE must be paper")
        self.cfg = cfg
        self.started = time.time()
        self.j = Journal(cfg.data_dir, "sniper")
        wallet_db = os.path.join(cfg.data_dir, "wallet_intelligence.sqlite")
        wallet_engine = WalletIntelligenceFlowSniper(
            WalletIntelligence(wallet_db),
            min_reserve_sol=float(os.environ.get("SNIPER_MIN_RESERVE_SOL", "1.0")),
            stake_sol=STAKE_USD / SOL_USD,
            signal_window_s=ENTRY_CONFIRM_SECONDS,
            min_confirmation_buy_sol=V2_CONFIRMATION_MIN_BUY_SOL,
            min_confirmation_move=V2_CONFIRMATION_MIN_INTRA_MOVE,
            min_execution_buy_sol=float(os.environ.get("SNIPER_MIN_EXECUTION_BUY_SOL", "1.0")),
        )
        self.wallet_intelligence_runner = WalletIntelligencePaperRunner(
            wallet_engine, wallet_db,
            execution_delay_s=float(os.environ.get("SNIPER_EXECUTION_DELAY_SECONDS", "0.5")),
            take_profit=TAKE_PROFIT, stop_loss=STOP_LOSS,
            max_hold_s=MAX_HOLD_SECONDS,
            gas_sol=(ROUND_TRIP_GAS_USD / SOL_USD),
        )
        self.wallet_intelligence_queue = queue.Queue()
        self.wallet_intelligence_worker = threading.Thread(
            target=self._wallet_intelligence_worker_loop,
            name="wallet-intelligence-paper-worker", daemon=True,
        )
        self.wallet_intelligence_worker.start()
        self.wallet_intelligence_last_slot = 0
        self.j.log(f"Paper wallet conversion snapshot: SOL/USD=${SOL_USD:.6f}; stake=${STAKE_USD:.2f}; starting wallet=${START_WALLET_USD:.2f}")
        self.event_audit = EventIntegrityAudit()
        # Charge half of the configured round-trip network/gas budget at each side.
        # USD is converted using this run's pinned SOL/USD snapshot.
        four_lane_gas_sol = (ROUND_TRIP_GAS_USD / 2.0) / SOL_USD
        # Four-lane TP/SL uses executable curve liquidation value, not spot marks.
        four_adapters = make_default_adapters(
            stake=FOUR_LANE_STAKE_SOL,
            delay_ms=max(1, int(ENTRY_CONFIRM_SECONDS * 1000 / 10)),
            take_profit=TAKE_PROFIT,
            stop_loss=STOP_LOSS,
            max_hold_ms=MAX_HOLD_SECONDS * 1000,
            min_buyers=2,
            gas_quote=four_lane_gas_sol,
            lane_a_max_hold_ms=10_000,
        )
        four_wallets = {
            lane: VirtualWallet(lane, FOUR_LANE_START_WALLET_SOL, gas_quote=four_lane_gas_sol)
            for lane in "ABCD"
        }
        self.four_lane_observer = FourLanePaperObserver(
            four_adapters, four_wallets, entry_window_seconds=ENTRY_WINDOW_SECONDS
        )
        self.j.log(f"Four-lane sniper entry window: first {ENTRY_WINDOW_SECONDS:.1f}s after launch")
        self.audit_issue_events = 0
        self.stale_transaction_skips = 0
        self.processed_feed_stale_skips = 0
        self.processed_feed_out_of_order_skips = 0
        self.processed_feed_errors = 0
        self.last_processed_source_received_ms = 0
        self.launches: dict[str, Launch] = {}
        self.wallet = START_WALLET_USD
        self.open_mint: str | None = None
        self.position: dict | None = None
        self.shadow_pending: dict[str, dict] = {}
        self.shadow_positions: dict[str, dict] = {}
        # Separate research lane: only enter when the signal transaction contains
        # at least two distinct non-creator buyers. Baseline and broad shadow stay unchanged.
        self.cluster_pending: dict[str, dict] = {}
        self.cluster_positions: dict[str, dict] = {}
        # One-position portfolio lane: same multi-buyer rule, but a shared single slot.
        self.cluster_portfolio_pending: dict[str, dict] = {}
        self.cluster_portfolio_position: dict | None = None
        # Isolated shadow candidate: lock a signal wallet after its first losing
        # portfolio trade in this session. Existing multi-buyer portfolio is unchanged.
        self.cluster_wallet_guard = ClusterPortfolioWalletGuard(
            self.j, stake_usd=STAKE_USD, take_profit=TAKE_PROFIT, stop_loss=STOP_LOSS,
            max_hold_seconds=MAX_HOLD_SECONDS, confirm_seconds=ENTRY_CONFIRM_SECONDS,
            entry_slippage=ENTRY_SLIPPAGE, exit_slippage=EXIT_SLIPPAGE,
            fee_rate=FEE_RATE, gas_usd=ROUND_TRIP_GAS_USD,
        )
        # Three isolated latency-aware wallet-guard variants. Existing lanes are untouched.
        self.latency_lanes = [
            LatencyAwareWalletGuard(
                self.j, latency_seconds=delay, stake_usd=STAKE_USD,
                take_profit=TAKE_PROFIT, stop_loss=STOP_LOSS,
                max_hold_seconds=MAX_HOLD_SECONDS, confirm_seconds=ENTRY_CONFIRM_SECONDS,
                entry_slippage=ENTRY_SLIPPAGE, exit_slippage=EXIT_SLIPPAGE,
                fee_rate=FEE_RATE, gas_usd=ROUND_TRIP_GAS_USD,
            )
            for delay in (0.5, 1.0, 1.5)
        ]
        # Isolated lane: all signals, fills and marks use transaction-complete snapshots.
        self.tx_lane = TransactionAwareLane(
            self.j, stake_usd=STAKE_USD, take_profit=TAKE_PROFIT, stop_loss=STOP_LOSS,
            max_hold_seconds=MAX_HOLD_SECONDS, confirm_seconds=ENTRY_CONFIRM_SECONDS,
            entry_slippage=ENTRY_SLIPPAGE, exit_slippage=EXIT_SLIPPAGE,
            fee_rate=FEE_RATE, gas_usd=ROUND_TRIP_GAS_USD,
        )
        # Separate stricter lane: signal -> strong confirmation -> later execution.
        self.transaction_sequence = 0
        self.v2_lane = HighConvictionConfirmationLane(
            self.j, stake_usd=STAKE_USD, take_profit=TAKE_PROFIT, stop_loss=STOP_LOSS,
            max_hold_seconds=MAX_HOLD_SECONDS, confirm_seconds=ENTRY_CONFIRM_SECONDS,
            entry_slippage=ENTRY_SLIPPAGE, exit_slippage=EXIT_SLIPPAGE,
            fee_rate=FEE_RATE, gas_usd=ROUND_TRIP_GAS_USD,
            min_confirmation_buyers=V2_CONFIRMATION_MIN_BUYERS,
            min_confirmation_buy_sol=V2_CONFIRMATION_MIN_BUY_SOL,
            min_confirmation_move=V2_CONFIRMATION_MIN_INTRA_MOVE,
        )
        # Isolated quality candidate: early entry, one attempt per mint, and a 25% TP.
        # The established v2 lane above remains unchanged for paired comparison.
        self.v3_lane = HighConvictionConfirmationLane(
            self.j, stake_usd=STAKE_USD, take_profit=V3_TAKE_PROFIT, stop_loss=STOP_LOSS,
            max_hold_seconds=MAX_HOLD_SECONDS, confirm_seconds=ENTRY_CONFIRM_SECONDS,
            entry_slippage=ENTRY_SLIPPAGE, exit_slippage=EXIT_SLIPPAGE,
            fee_rate=FEE_RATE, gas_usd=ROUND_TRIP_GAS_USD,
            min_confirmation_buyers=V2_CONFIRMATION_MIN_BUYERS,
            min_confirmation_buy_sol=V2_CONFIRMATION_MIN_BUY_SOL,
            min_confirmation_move=V2_CONFIRMATION_MIN_INTRA_MOVE,
            event_prefix="sniper_v3",
            max_entry_age_seconds=V3_MAX_ENTRY_AGE_SECONDS,
            one_entry_per_mint=True,
        )
        self.stats = {
            "creates": 0, "sol_launches": 0, "trades_recorded": 0,
            "first_buy_signals": 0, "entries_filled": 0, "entries_rejected_busy": 0,
            "entries_expired": 0, "exits": 0, "wins": 0, "losses": 0,
            "skips": {},
        }
        self.state_store = PaperLaneStateStore(os.path.join(cfg.data_dir, "sniper_lane_state.json"))
        self._restore_state()

    @staticmethod
    def spot_sol(ev: dict) -> float:
        vq, vt = ev.get("virtual_sol_reserves") or 0, ev.get("virtual_token_reserves") or 0
        return (vq / 1e9) / (vt / 1e6) if vq > 0 and vt > 0 else 0.0

    def _skip(self, reason: str):
        self.stats["skips"][reason] = self.stats["skips"].get(reason, 0) + 1



    def _wallet_intelligence_worker_loop(self):
        while True:
            item = self.wallet_intelligence_queue.get()
            try:
                if item is None:
                    return
                tx_summary, observed_at = item
                result = self.wallet_intelligence_runner.process(tx_summary, observed_at=observed_at)
                self.j.write("sniper_wallet_intelligence", {
                    "mint": tx_summary.get("mint"), "signature": tx_summary.get("signature"),
                    "slot": tx_summary.get("slot"), "observed_at_epoch": round(float(observed_at), 6),
                    "feed_age_seconds": tx_summary.get("feed_latency_seconds"),
                    "source_mode": "processed_websocket", **result,
                })
            except Exception as exc:
                self.j.write("sniper_wallet_intelligence_worker_errors", {
                    "error_type": type(exc).__name__, "error": str(exc),
                    "mint": item[0].get("mint") if item else None,
                    "signature": item[0].get("signature") if item else None,
                })
                self.j.log(f"wallet-intelligence worker error: {type(exc).__name__}: {exc}")
            finally:
                self.wallet_intelligence_queue.task_done()

    def _stop_wallet_intelligence_worker(self):
        worker = getattr(self, "wallet_intelligence_worker", None)
        if worker and worker.is_alive():
            self.wallet_intelligence_queue.join()
            self.wallet_intelligence_queue.put(None)
            worker.join(timeout=30)
            if worker.is_alive():
                raise RuntimeError("wallet-intelligence worker did not stop cleanly")

    def _dispatch_wallet_intelligence_processed(self, events, signature, slot,
                                                 source_received_at, decision_received_at,
                                                 eligible_launches):
        """Queue fresh processed-feed summaries for ordered off-loop evaluation."""
        trade_events = [event for kind, event in events if kind == "trade"]
        trade_mints = sorted({str(event.get("mint")) for event in trade_events if event.get("mint")})
        registered_mints = sorted(set(trade_mints) & set(eligible_launches))
        missing_mints = sorted(set(trade_mints) - set(eligible_launches))
        for mint in missing_mints:
            self.j.write("sniper_wallet_intelligence_skips", {
                "mint": mint, "signature": signature, "slot": slot,
                "source_mode": "processed_websocket",
                "decision": "processed_trade_missing_launch_registry",
                "event_count": sum(1 for event in trade_events if str(event.get("mint")) == mint),
            })

        summaries = build_transaction_summaries(events, eligible_launches, str(signature), int(slot))
        dispatched = 0
        outside_tail = 0
        stale = 0
        for tx_summary in summaries:
            if int(tx_summary.get("t_plus") or 0) > TAIL_SECONDS:
                outside_tail += 1
                self.j.write("sniper_wallet_intelligence_skips", {
                    "mint": tx_summary.get("mint"), "signature": signature,
                    "slot": slot, "source_mode": "processed_websocket",
                    "t_plus": tx_summary.get("t_plus"), "tail_seconds": TAIL_SECONDS,
                    "decision": "processed_trade_outside_launch_tail",
                })
                continue
            event_ts = float(tx_summary.get("timestamp") or 0)
            feed_age = float(source_received_at) - event_ts
            if event_ts <= 0 or not -2.0 <= feed_age <= MAX_FEED_AGE_SECONDS:
                stale += 1
                self.j.write("sniper_wallet_intelligence_skips", {
                    "mint": tx_summary.get("mint"), "signature": signature,
                    "slot": slot, "source_mode": "processed_websocket",
                    "feed_age_seconds": round(feed_age, 6),
                    "decision": "stale_or_invalid_processed_transaction",
                })
                continue
            tx_summary["observed_at_epoch"] = round(float(decision_received_at), 6)
            tx_summary["feed_received_at_epoch"] = round(float(source_received_at), 6)
            tx_summary["feed_latency_seconds"] = round(feed_age, 6)
            tx_summary["source_mode"] = "processed_websocket"
            self.j.write("sniper_wallet_intelligence_transactions", tx_summary)
            self.wallet_intelligence_queue.put((tx_summary, float(decision_received_at)))
            dispatched += 1
        self.j.write("sniper_wallet_intelligence_coverage", {
            "signature": str(signature), "slot": int(slot),
            "source_mode": "processed_websocket",
            "trade_event_count": len(trade_events),
            "unique_trade_mints": len(trade_mints),
            "registered_trade_mints": len(registered_mints),
            "missing_launch_registry_mints": len(missing_mints),
            "missing_mints_sample": missing_mints[:20],
            "summaries_built": len(summaries),
            "summaries_dispatched": dispatched,
            "outside_tail_summaries": outside_tail,
            "stale_summaries": stale,
            "eligible_launch_count": len(eligible_launches),
        })
        return dispatched

    def on_processed_events(self, events, signature, slot, received_at, source_endpoint=""):
        """Dispatch timely processed websocket events to the paper-only four-lane observer.

        Confirmed-block recovery remains responsible for canonical audit and research
        capture. It no longer gates the live paper observer behind its recovery queue.
        """
        if not events or not signature:
            return None
        if isinstance(slot, bool) or not isinstance(slot, int) or slot <= 0:
            self.processed_feed_out_of_order_skips += 1
            self.j.write("sniper_four_lane_dispatch_skips", {
                "signature": str(signature), "slot": slot,
                "decision": "skipped_missing_or_invalid_processed_slot",
            })
            return None

        source_received_at = float(received_at)
        source_received_ms = int(source_received_at * 1000)
        if source_received_ms < self.last_processed_source_received_ms:
            self.processed_feed_out_of_order_skips += 1
            self.j.write("sniper_four_lane_dispatch_skips", {
                "signature": str(signature), "slot": slot,
                "source_received_ms": source_received_ms,
                "last_source_received_ms": self.last_processed_source_received_ms,
                "decision": "skipped_non_monotonic_processed_receive_time",
            })
            return None
        self.last_processed_source_received_ms = source_received_ms

        discovery_deadline = self.started + DISCOVERY_SECONDS
        for kind, event in events:
            if kind != "create":
                continue
            mint = event.get("mint")
            if not mint or mint in self.launches:
                continue
            created_at = int(event.get("timestamp") or source_received_at)
            if not int(self.started) <= created_at <= int(discovery_deadline):
                continue
            launch = Launch(
                mint=mint, created_at=created_at, creator=event.get("creator"),
                symbol=event.get("symbol") or mint[:8], name=event.get("name") or "",
                create_signature=signature, quote_mint=event.get("quote_mint") or SOL,
                is_mayhem_mode=bool(event.get("is_mayhem_mode")),
                is_cashback_enabled=bool(event.get("is_cashback_enabled")),
            )
            self.launches[mint] = launch
            self.stats["creates"] += 1
            if launch.quote_mint == SOL:
                self.stats["sol_launches"] += 1
            self.j.write("sniper_launches", {
                "mint": mint, "symbol": launch.symbol, "name": launch.name,
                "creator": launch.creator, "created_at": launch.created_at,
                "create_signature": signature, "slot": slot,
                "quote_mint": launch.quote_mint,
                "is_mayhem_mode": launch.is_mayhem_mode,
                "is_cashback_enabled": launch.is_cashback_enabled,
                "decision": "watching" if launch.quote_mint == SOL else "observe_only_non_sol_quote",
                "discovery_source": "processed_websocket",
            })

        trade_events = [event for kind, event in events if kind == "trade"]
        feed_age_seconds = None
        processing_feed_age_seconds = None
        if trade_events:
            timestamps = [int(event.get("timestamp") or 0) for event in trade_events]
            if any(timestamp <= 0 for timestamp in timestamps):
                feed_age_seconds = None
            else:
                oldest_event_timestamp = min(timestamps)
                feed_age_seconds = source_received_at - oldest_event_timestamp
            if feed_age_seconds is None or not -2.0 <= feed_age_seconds <= MAX_FEED_AGE_SECONDS:
                self.processed_feed_stale_skips += 1
                self.j.write("sniper_four_lane_dispatch_skips", {
                    "signature": str(signature), "slot": slot,
                    "source_received_ms": source_received_ms,
                    "feed_age_seconds": feed_age_seconds,
                    "max_allowed_age_seconds": MAX_FEED_AGE_SECONDS,
                    "decision": "skipped_stale_processed_feed",
                })
                self._persist_state()
                return None

            decision_received_ms = max(
                source_received_ms,
                int(time.time() * 1000),
                self.four_lane_observer.last_received_ms + 1,
            )
            processing_feed_age_seconds = decision_received_ms / 1000.0 - oldest_event_timestamp
            if not -2.0 <= processing_feed_age_seconds <= MAX_FEED_AGE_SECONDS:
                self.processed_feed_stale_skips += 1
                self.j.write("sniper_four_lane_dispatch_skips", {
                    "signature": str(signature), "slot": slot,
                    "source_received_ms": source_received_ms,
                    "decision_received_ms": decision_received_ms,
                    "source_feed_age_seconds": round(feed_age_seconds, 6),
                    "processing_feed_age_seconds": round(processing_feed_age_seconds, 6),
                    "max_allowed_age_seconds": MAX_FEED_AGE_SECONDS,
                    "decision": "skipped_stale_before_strategy_evaluation",
                })
                self._persist_state()
                return None
        else:
            decision_received_ms = max(
                source_received_ms,
                int(time.time() * 1000),
                self.four_lane_observer.last_received_ms + 1,
            )

        if slot < self.wallet_intelligence_last_slot:
            self.processed_feed_out_of_order_skips += 1
            self.j.write("sniper_four_lane_dispatch_skips", {
                "signature": str(signature), "slot": slot,
                "last_slot": self.four_lane_observer.last_slot,
                "source_received_ms": source_received_ms,
                "decision_received_ms": decision_received_ms,
                "decision": "skipped_out_of_order_processed_notification",
            })
            self._persist_state()
            return None

        self.wallet_intelligence_last_slot = max(self.wallet_intelligence_last_slot, slot)
        discovery_deadline = self.started + DISCOVERY_SECONDS
        eligible_launches = {
            mint: launch for mint, launch in self.launches.items()
            if int(self.started) <= int(launch.created_at) <= int(discovery_deadline)
        }
        # Preserve the exact timely processed payloads so future strategy replays
        # do not depend on the slower confirmed-block audit queue.
        self.j.write("sniper_processed_events", {
            "signature": str(signature), "slot": slot,
            "source_received_at_epoch": source_received_at,
            "source_received_ms": source_received_ms,
            "decision_received_ms": decision_received_ms,
            "source_endpoint": source_endpoint or "",
            "source_feed_age_seconds": (
                round(feed_age_seconds, 6) if feed_age_seconds is not None else None
            ),
            "processing_feed_age_seconds": (
                round(processing_feed_age_seconds, 6)
                if processing_feed_age_seconds is not None else None
            ),
            "eligible_mints": sorted(eligible_launches),
            "events": [{"kind": kind, "event": event} for kind, event in events],
        })
        # Timer state is advanced on the same decision clock used by the observer.
        wallet_dispatch_count = self._dispatch_wallet_intelligence_processed(
            events, signature, slot, source_received_at,
            decision_received_ms / 1000.0, eligible_launches
        )
        self.j.write("sniper_wallet_intelligence_feed_dispatch", {
            "signature": str(signature), "slot": slot, "source_mode": "processed_websocket",
            "summaries_dispatched": wallet_dispatch_count,
            "source_received_at_epoch": round(source_received_at, 6),
            "decision_received_at_epoch": round(decision_received_ms / 1000.0, 6),
        })
        self.four_lane_observer.timer_tick(decision_received_ms)
        result = self.four_lane_observer.process_canonical_transaction(
            events, eligible_launches, str(signature), slot, decision_received_ms
        )
        execution = result.get("execution") or {}
        self.j.write("sniper_four_lane_dispatch", {
            "signature": str(signature), "source_slot": slot, "dispatch_slot": slot,
            "source_received_ms": source_received_ms,
            "dispatch_received_ms": decision_received_ms,
            "source_endpoint": source_endpoint or "",
            "source_mode": "processed_websocket",
            "feed_age_seconds": round(feed_age_seconds, 6) if feed_age_seconds is not None else None,
            "processing_feed_age_seconds": (
                round(processing_feed_age_seconds, 6)
                if processing_feed_age_seconds is not None else None
            ),
            "observer_sequence": result.get("sequence"),
            "summaries_processed": result.get("summaries_processed", 0),
            "submitted": result.get("submitted", []),
            "rejected": result.get("rejected", []),
            "execution_status": execution.get("status"),
            "applied_transactions": self.four_lane_observer.coordinator.applied_transactions,
        })
        self._persist_state()
        return result

    def on_events(self, events, signature, slot, received_at, source_endpoint="", recovery_metadata=None):
        # Keep websocket arrival separate from the time canonical confirmed data
        # actually becomes available to the strategy. A queued block must not be
        # backdated to its earlier processed-notification timestamp.
        source_received_at = float(received_at)
        recovery_metadata = recovery_metadata if isinstance(recovery_metadata, dict) else {}
        confirmed_at_ms = recovery_metadata.get("confirmed_at_ms")
        confirmed_at = (
            float(confirmed_at_ms) / 1000.0
            if isinstance(confirmed_at_ms, (int, float)) and not isinstance(confirmed_at_ms, bool)
            and confirmed_at_ms > 0 else None
        )
        processing_at = max(source_received_at, confirmed_at) if confirmed_at is not None else source_received_at
        processing_ms = int(processing_at * 1000)
        observation_known = recovery_metadata.get("was_observed_processed") is not False
        # Audit decoded event envelopes using the original websocket receive time.
        received_ms = int(source_received_at * 1000)
        for event_index, (kind, ev) in enumerate(events):
            payload = json.dumps(ev, sort_keys=True, separators=(",", ":"), default=str)
            payload_digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
            audit_record = self.event_audit.ingest(Envelope(
                signature=str(signature or ""), slot=slot, received_ms=received_ms,
                event_index=event_index, event_type=str(kind), mint=ev.get("mint"),
                payload_digest=payload_digest, source_endpoint=source_endpoint or "",
            ))
            self.j.write("sniper_event_audit", audit_record)
            self.j.write("sniper_canonical_events", {
                "signature": str(signature or ""), "slot": slot,
                "event_index": event_index, "event_type": kind,
                "mint": ev.get("mint"), "received_ms": received_ms,
                "processing_at_ms": processing_ms,
                "recovery_queue_delay_seconds": (
                    round(max(0.0, processing_at - source_received_at), 6)
                    if observation_known else None
                ),
                "source_endpoint": source_endpoint or "",
                "payload_digest": payload_digest, "payload": ev,
                **recovery_metadata,
            })
            if audit_record["issues"]:
                self.audit_issue_events += 1
                self.j.write("sniper_event_audit_issues", {
                    "signature": signature, "slot": slot, "event_index": event_index,
                    "issues": audit_record["issues"], "mint": ev.get("mint"),
                })
            if kind == "create":
                mint = ev["mint"]
                created_at = int(ev.get("timestamp") or received_at)
                # Recovery can deliver a launch after discovery closes. Keep it when
                # its canonical on-chain creation time falls inside the discovery hour.
                discovery_deadline = self.started + DISCOVERY_SECONDS
                delayed_recovery = processing_at > discovery_deadline
                if mint in self.launches or (delayed_recovery and not int(self.started) <= created_at <= int(discovery_deadline)):
                    continue
                c = Launch(
                    mint=mint, created_at=created_at, creator=ev.get("creator"),
                    symbol=ev.get("symbol") or mint[:8], name=ev.get("name") or "",
                    create_signature=signature, quote_mint=ev.get("quote_mint") or SOL,
                    is_mayhem_mode=bool(ev.get("is_mayhem_mode")),
                    is_cashback_enabled=bool(ev.get("is_cashback_enabled")),
                )
                self.launches[mint] = c
                self.stats["creates"] += 1
                if c.quote_mint == SOL:
                    self.stats["sol_launches"] += 1
                self.j.write("sniper_launches", {
                    "mint": mint, "symbol": c.symbol, "name": c.name, "creator": c.creator,
                    "created_at": c.created_at, "create_signature": signature, "slot": slot or 0,
                    "quote_mint": c.quote_mint, "is_mayhem_mode": c.is_mayhem_mode,
                    "is_cashback_enabled": c.is_cashback_enabled,
                    "discovery_source": "confirmed_recovery",
                    "recovery_processing_delay_seconds": round(max(0.0, processing_at - source_received_at), 6),
                    "decision": "watching" if c.quote_mint == SOL else "observe_only_non_sol_quote",
                })
            elif kind == "trade":
                c = self.launches.get(ev["mint"])
                if c is None:
                    continue
                t = int(ev["timestamp"]) - c.created_at
                if t < 0 or t > TAIL_SECONDS:
                    continue
                price = self.spot_sol(ev) if c.quote_mint == SOL else 0.0
                c.observed_trades += 1
                trader = ev.get("user")
                side = "buy" if ev.get("is_buy") else "sell"
                self.stats["trades_recorded"] += 1
                self.j.write("sniper_tape", {
                    "mint": c.mint, "symbol": c.symbol, "t_plus": t, "block_timestamp": int(ev["timestamp"]),
                    "slot": slot or 0, "signature": signature, "side": side, "trader": trader,
                    "creator": ev.get("creator"), "quote_mint": ev.get("quote_mint") or c.quote_mint,
                    "price_sol": price or None, "sol_amount_raw": ev.get("sol_amount"),
                    "token_amount_raw": ev.get("token_amount"), "virtual_sol_reserves_raw": ev.get("virtual_sol_reserves"),
                    "virtual_token_reserves_raw": ev.get("virtual_token_reserves"),
                    "fee_bps": ev.get("fee_bps"), "fee_raw": ev.get("fee"),
                    "creator_fee_bps": ev.get("creator_fee_bps"), "creator_fee_raw": ev.get("creator_fee"),
                    "buyback_bps": ev.get("buyback_bps"), "buyback_fee_raw": ev.get("buyback_fee"),
                    "cashback_bps": ev.get("cashback_bps"), "cashback_fee_raw": ev.get("cashback"),
                    "mayhem_mode": ev.get("mayhem_mode", c.is_mayhem_mode), "ix_name": ev.get("ix_name"),
                    "real_sol_reserves_raw": ev.get("real_sol_reserves"),
                    "real_token_reserves_raw": ev.get("real_token_reserves"),
                })
                if c.quote_mint != SOL or not price:
                    continue
                pass  # The selected strategy is evaluated from canonical transaction summaries only.
            elif kind == "complete":
                c = self.launches.get(ev["mint"])
                if c:
                    self.j.write("sniper_launch_events", {
                        "mint": c.mint, "event": "bonding_curve_complete",
                        "t_plus": int(ev.get("timestamp") or c.created_at) - c.created_at,
                        "signature": signature, "slot": slot or 0,
                    })

        # Recovered confirmed blocks can arrive long after their on-chain timestamps.
        # Keep them in the research tape, but never let stale history create paper fills.
        trade_events = [ev for kind, ev in events if kind == "trade"]
        event_timestamps = [int(ev.get("timestamp") or 0) for ev in trade_events]
        feed_age_seconds = None
        source_feed_age_seconds = None
        feed_is_fresh = True
        if trade_events:
            if not event_timestamps or any(ts <= 0 for ts in event_timestamps):
                feed_is_fresh = False
            elif min(event_timestamps) >= 1_000_000_000:
                # Actionable age is measured when canonical confirmed data is
                # available, not when the earlier websocket hint first arrived.
                feed_age_seconds = processing_at - min(event_timestamps)
                source_feed_age_seconds = source_received_at - min(event_timestamps)
                feed_is_fresh = -2.0 <= feed_age_seconds <= MAX_FEED_AGE_SECONDS
        if not feed_is_fresh:
            self.stale_transaction_skips += 1
            self.j.write("sniper_stale_transactions", {
                "signature": str(signature or ""), "slot": int(slot or 0),
                "received_at_epoch": round(source_received_at, 6),
                "confirmed_at_epoch": round(confirmed_at, 6) if confirmed_at is not None else None,
                "processing_at_epoch": round(processing_at, 6),
                "oldest_event_timestamp": min(event_timestamps) if event_timestamps else None,
                "feed_age_seconds": round(feed_age_seconds, 6) if feed_age_seconds is not None else None,
                "source_feed_age_seconds": round(source_feed_age_seconds, 6) if source_feed_age_seconds is not None else None,
                "recovery_queue_delay_seconds": (
                    round(max(0.0, processing_at - source_received_at), 6)
                    if observation_known else None
                ),
                "max_allowed_age_seconds": MAX_FEED_AGE_SECONDS,
                "decision": "record_only_skip_strategy_dispatch",
            })

        # Feed callbacks contain all decoded events for one Solana signature.
        # Aggregate after legacy lanes, then run the isolated transaction-complete lane.
        self.transaction_sequence += 1
        summaries = build_transaction_summaries(events, self.launches, signature, slot)
        for tx_summary in summaries:
            tx_summary["observation_sequence"] = self.transaction_sequence
            # Replays use the time confirmed data was actually available.
            # Preserve websocket arrival separately for feed diagnostics.
            tx_summary["observed_at_epoch"] = round(processing_at, 6)
            tx_summary["feed_received_at_epoch"] = round(source_received_at, 6) if observation_known else None
            tx_summary["confirmed_at_epoch"] = round(confirmed_at, 6) if confirmed_at is not None else None
            tx_summary["feed_latency_seconds"] = (
                round(source_received_at - tx_summary["timestamp"], 6)
                if observation_known else None
            )
            tx_summary["processing_latency_seconds"] = round(processing_at - tx_summary["timestamp"], 6)
            tx_summary["recovery_queue_delay_seconds"] = (
                round(max(0.0, processing_at - source_received_at), 6)
                if observation_known else None
            )
            self.j.write("sniper_transactions", tx_summary)
            if feed_is_fresh:
                # Selected Wallet Intelligence runs on timely processed websocket data.
                # Confirmed recovery is archival/diagnostic only for this strategy.
                self.v2_lane.process(tx_summary)  # diagnostic comparator only.
        # Canonical recovery is retained for audit/research, but it must not
        # gate or replay the processed-websocket four-lane paper observer.
        self.j.write("sniper_four_lane_confirmed_audit", {
            "signature": str(signature or ""), "source_slot": int(slot or 0),
            "source_received_ms": received_ms,
            "confirmed_at_ms": int(confirmed_at_ms) if isinstance(confirmed_at_ms, (int, float)) and not isinstance(confirmed_at_ms, bool) else None,
            "processing_at_ms": processing_ms,
            "feed_age_seconds": round(feed_age_seconds, 6) if feed_age_seconds is not None else None,
            "source_feed_age_seconds": round(source_feed_age_seconds, 6) if source_feed_age_seconds is not None else None,
            "recovery_queue_delay_seconds": (
                round(max(0.0, processing_at - source_received_at), 6)
                if observation_known else None
            ),
            "decision": "canonical_audit_only_processed_feed_dispatch_is_authoritative",
        })
        self._persist_state()


    def _lane_snapshot(self):
        return {
            "cluster_wallet_guard": snapshot_lane(self.cluster_wallet_guard),
            "latency_lanes": [snapshot_lane(x) for x in self.latency_lanes],
            "transaction_lane": snapshot_lane(self.tx_lane),
            "v2_lane": snapshot_lane(self.v2_lane),
            "v3_lane": snapshot_lane(self.v3_lane),
        }

    def _persist_state(self):
        state = {
            "wallet": self.wallet, "open_mint": self.open_mint,
            "position": self.position, "shadow_pending": self.shadow_pending,
            "shadow_positions": self.shadow_positions,
            "cluster_pending": self.cluster_pending, "cluster_positions": self.cluster_positions,
            "cluster_portfolio_pending": self.cluster_portfolio_pending,
            "cluster_portfolio_position": self.cluster_portfolio_position,
            "launches": {k: asdict(v) for k,v in self.launches.items()},
            "stats": self.stats, "transaction_sequence": self.transaction_sequence,
            "lanes": self._lane_snapshot(),
            "four_lane_observer": self.four_lane_observer.snapshot(),
            "processed_feed_stale_skips": self.processed_feed_stale_skips,
            "processed_feed_out_of_order_skips": self.processed_feed_out_of_order_skips,
            "processed_feed_errors": self.processed_feed_errors,
            "last_processed_source_received_ms": self.last_processed_source_received_ms,
        }
        self.state_store.save(state)

    def _restore_state(self):
        state = self.state_store.load()
        if state is None: return
        required = {"wallet","open_mint","position","shadow_pending","shadow_positions",
                    "cluster_pending","cluster_positions","cluster_portfolio_pending",
                    "cluster_portfolio_position","launches","stats","transaction_sequence","lanes"}
        if not required.issubset(state): raise RuntimeError("paper lane snapshot fields mismatch")
        # Restore legacy state and the isolated four-lane observer if available.
        self.wallet=state["wallet"]
        self.open_mint=state["open_mint"]
        self.position=state["position"]
        for attr in ("shadow_pending","shadow_positions","cluster_pending","cluster_positions",
                     "cluster_portfolio_pending"):
            setattr(self,attr,state[attr])
        self.cluster_portfolio_position=state["cluster_portfolio_position"]
        self.launches={k:Launch(**v) for k,v in state["launches"].items()}
        self.stats=state["stats"]
        self.transaction_sequence=state["transaction_sequence"]
        self.processed_feed_stale_skips = int(state.get("processed_feed_stale_skips", 0))
        self.processed_feed_out_of_order_skips = int(state.get("processed_feed_out_of_order_skips", 0))
        self.processed_feed_errors = int(state.get("processed_feed_errors", 0))
        self.last_processed_source_received_ms = int(state.get("last_processed_source_received_ms", 0))
        lanes=state["lanes"]
        restore_lane(self.cluster_wallet_guard,lanes["cluster_wallet_guard"])
        if len(lanes["latency_lanes"]) != len(self.latency_lanes): raise RuntimeError("latency lane snapshot mismatch")
        for lane,saved in zip(self.latency_lanes,lanes["latency_lanes"]): restore_lane(lane,saved)
        restore_lane(self.tx_lane,lanes["transaction_lane"])
        restore_lane(self.v2_lane,lanes["v2_lane"])
        restore_lane(self.v3_lane,lanes["v3_lane"])
        if "four_lane_observer" in state:
            self.four_lane_observer = FourLanePaperObserver.from_snapshot(
                state["four_lane_observer"], self.four_lane_observer.adapters,
                entry_window_seconds=ENTRY_WINDOW_SECONDS,
            )
        self.j.log("Restored paper lane state snapshot; event replay across partial callback boundaries remains quarantined by dispatch ledger.")

    def _trade_launch(self, c: Launch, ev: dict, signature: str, price: float, t: int):
        side_buy = bool(ev.get("is_buy"))
        if self.position and self.position["mint"] == c.mint:
            self._manage_position(c, ev, signature, price, t)
            return
        if c.entry_pending and c.entry_price is None:
            if signature == c.first_buy_signature:
                return
            delay = int(ev["timestamp"]) - int(c.first_buy_timestamp or ev["timestamp"])
            if delay > ENTRY_CONFIRM_SECONDS:
                c.entry_pending = False
                c.entry_status = "expired_no_following_trade"
                self.stats["entries_expired"] += 1
                self.j.write("sniper_decisions", {"mint": c.mint, "decision": c.entry_status, "delay_seconds": delay})
                return
            if self.open_mint is not None:
                c.entry_pending = False
                c.entry_status = "rejected_portfolio_busy"
                self.stats["entries_rejected_busy"] += 1
                self._skip("portfolio_busy")
                self.j.write("sniper_decisions", {"mint": c.mint, "decision": c.entry_status, "delay_seconds": delay})
                return
            self._enter(c, ev, signature, price, t, delay)
            return
        if c.first_buy_signature is None and side_buy:
            if signature == c.create_signature:
                return
            if ev.get("user") and ev.get("user") == c.creator:
                c.entry_status = "creator_first_buyer_skipped"
                self._skip("creator_first_buyer")
                return
            c.first_buy_signature = signature
            c.first_buy_timestamp = int(ev["timestamp"])
            c.entry_pending = True
            c.entry_status = "first_buy_signal"
            self.stats["first_buy_signals"] += 1
            self.j.write("sniper_decisions", {
                "mint": c.mint, "decision": "first_buy_signal", "signal_t_plus": t,
                "signal_signature": signature, "signal_wallet": ev.get("user"), "signal_price_sol": price,
            })

    def _enter(self, c: Launch, ev: dict, signature: str, price: float, t: int, delay: int):
        entry_fill = price * (1.0 + ENTRY_SLIPPAGE)
        c.entry_price, c.entry_timestamp, c.entry_signature = price, int(ev["timestamp"]), signature
        c.entry_pending = False
        c.entry_status = "filled_paper"
        self.open_mint = c.mint
        self.position = {
            "mint": c.mint, "symbol": c.symbol, "stake_usd": STAKE_USD,
            "entry_price_sol": price, "entry_fill_price_sol": entry_fill,
            "entry_timestamp": int(ev["timestamp"]), "entry_t_plus": t,
            "entry_signature": signature, "signal_signature": c.first_buy_signature,
            "entry_delay_seconds": delay,
            "last_price_sol": price, "last_price_timestamp": int(ev["timestamp"]),
        }
        self.stats["entries_filled"] += 1
        self.j.write("sniper_entries", {**self.position, "mode": "paper"})
        self.j.log(f"SNIPER PAPER ENTRY {c.symbol} {c.mint[:8]} t+{t}s delay={delay}s")

    def _manage_position(self, c: Launch, ev: dict, signature: str, price: float, t: int):
        p = self.position
        if not p or signature == p["entry_signature"]:
            return
        p["last_price_sol"] = price
        p["last_price_timestamp"] = int(ev["timestamp"])
        move = price / p["entry_price_sol"] - 1.0
        held = int(ev["timestamp"]) - p["entry_timestamp"]
        reason = None
        if move >= TAKE_PROFIT:
            reason = "take_profit"
        elif move <= -STOP_LOSS:
            reason = "stop_loss"
        elif held >= MAX_HOLD_SECONDS:
            reason = "time_cap"
        if reason:
            exit_fill = price * (1.0 - EXIT_SLIPPAGE)
            net_mult = (exit_fill / p["entry_fill_price_sol"]) * ((1.0 - FEE_RATE) ** 2)
            gross_pnl = p["stake_usd"] * (net_mult - 1.0)
            net_pnl = gross_pnl - ROUND_TRIP_GAS_USD
            self.wallet += net_pnl
            rec = {
                **p, "exit_price_sol": price, "exit_fill_price_sol": exit_fill,
                "exit_timestamp": int(ev["timestamp"]), "exit_t_plus": t,
                "exit_signature": signature, "exit_reason": reason, "hold_seconds": held,
                "gross_return": round(net_mult - 1.0, 6), "net_pnl_usd": round(net_pnl, 6),
                "wallet_after_usd": round(self.wallet, 6), "market_move_at_exit": round(move, 6),
                "entry_slippage": ENTRY_SLIPPAGE, "exit_slippage": EXIT_SLIPPAGE,
                "fee_rate_each_side": FEE_RATE, "round_trip_gas_usd": ROUND_TRIP_GAS_USD,
            }
            self.j.write("sniper_trades", rec)
            self.stats["exits"] += 1
            if net_pnl > 0:
                self.stats["wins"] += 1
            else:
                self.stats["losses"] += 1
            self.j.log(f"SNIPER PAPER EXIT {c.symbol} {reason} net {net_pnl:+.4f} wallet {self.wallet:.4f}")
            c.exit_status = reason
            self.position = None
            self.open_mint = None


    def _shadow_process(self, c: Launch, ev: dict, signature: str, price: float, t: int):
        """Independent per-mint shadow lane; never blocked by the baseline portfolio."""
        side_buy = bool(ev.get("is_buy"))
        pending = self.shadow_pending.get(c.mint)
        pos = self.shadow_positions.get(c.mint)
        if pos:
            if signature == pos["entry_signature"]:
                return
            pos["last_price_sol"] = price
            pos["last_price_timestamp"] = int(ev["timestamp"])
            move = price / pos["entry_price_sol"] - 1.0
            held = int(ev["timestamp"]) - pos["entry_timestamp"]
            reason = "take_profit" if move >= TAKE_PROFIT else "stop_loss" if move <= -STOP_LOSS else "time_cap" if held >= MAX_HOLD_SECONDS else None
            if reason:
                self._close_shadow(c.mint, price, int(ev["timestamp"]), t, signature, reason, 0)
            return
        if pending:
            if signature == pending["signal_signature"]:
                return
            delay = int(ev["timestamp"]) - pending["signal_timestamp"]
            if delay > ENTRY_CONFIRM_SECONDS:
                self.shadow_pending.pop(c.mint, None)
                self.j.write("sniper_shadow_decisions", {"mint": c.mint, "decision": "expired_no_following_trade", "delay_seconds": delay})
                return
            fill = {
                "mint": c.mint, "symbol": c.symbol, "signal_wallet": pending["signal_wallet"],
                "signal_signature": pending["signal_signature"], "signal_timestamp": pending["signal_timestamp"],
                "entry_signature": signature, "entry_timestamp": int(ev["timestamp"]),
                "entry_t_plus": t, "entry_delay_seconds": delay, "stake_usd": STAKE_USD,
                "entry_price_sol": price, "entry_fill_price_sol": price * (1.0 + ENTRY_SLIPPAGE),
                "last_price_sol": price, "last_price_timestamp": int(ev["timestamp"]),
            }
            self.shadow_pending.pop(c.mint, None)
            self.shadow_positions[c.mint] = fill
            self.j.write("sniper_shadow_entries", fill)
            return
        if side_buy and signature != c.create_signature and c.first_buy_signature is None:
            trader = ev.get("user")
            if trader and trader == c.creator:
                return
            self.shadow_pending[c.mint] = {
                "signal_signature": signature, "signal_timestamp": int(ev["timestamp"]),
                "signal_wallet": trader,
            }
            self.j.write("sniper_shadow_decisions", {
                "mint": c.mint, "decision": "first_buy_signal",
                "signal_signature": signature, "signal_wallet": trader,
                "signal_timestamp": int(ev["timestamp"]), "signal_t_plus": t,
            })


    def _cluster_process(self, c: Launch, ev: dict, signature: str, price: float, t: int):
        """Research-only lane requiring multiple non-creator buyers in the signal transaction."""
        side_buy = bool(ev.get("is_buy"))
        trader = ev.get("user")
        pending = self.cluster_pending.get(c.mint)
        pos = self.cluster_positions.get(c.mint)

        if pos:
            if signature == pos["entry_signature"]:
                return
            pos["last_price_sol"] = price
            pos["last_price_timestamp"] = int(ev["timestamp"])
            move = price / pos["entry_price_sol"] - 1.0
            held = int(ev["timestamp"]) - pos["entry_timestamp"]
            reason = "take_profit" if move >= TAKE_PROFIT else "stop_loss" if move <= -STOP_LOSS else "time_cap" if held >= MAX_HOLD_SECONDS else None
            if reason:
                self._close_cluster(c.mint, price, int(ev["timestamp"]), t, signature, reason, 0)
            return

        if pending:
            if signature == pending["signal_signature"]:
                if side_buy and trader and trader != c.creator:
                    pending["signal_buyers"].add(trader)
                    pending["signal_buy_count"] += 1
                elif not side_buy:
                    pending["signal_sell_count"] += 1
                return

            delay = int(ev["timestamp"]) - pending["signal_timestamp"]
            if delay > ENTRY_CONFIRM_SECONDS:
                self.cluster_pending.pop(c.mint, None)
                self.j.write("sniper_cluster_decisions", {
                    "mint": c.mint, "decision": "expired_no_following_transaction",
                    "delay_seconds": delay,
                    "signal_transaction_buyer_count": len(pending["signal_buyers"]),
                })
                return

            buyer_count = len(pending["signal_buyers"])
            if buyer_count < 2:
                self.cluster_pending.pop(c.mint, None)
                self.j.write("sniper_cluster_decisions", {
                    "mint": c.mint, "decision": "rejected_single_buyer_signal_transaction",
                    "signal_transaction_buyer_count": buyer_count,
                    "signal_transaction_buy_count": pending["signal_buy_count"],
                    "signal_transaction_sell_count": pending["signal_sell_count"],
                })
                return

            fill = {
                "mint": c.mint, "symbol": c.symbol, "signal_wallet": pending["signal_wallet"],
                "signal_signature": pending["signal_signature"], "signal_timestamp": pending["signal_timestamp"],
                "signal_transaction_buyer_count": buyer_count,
                "signal_transaction_buy_count": pending["signal_buy_count"],
                "signal_transaction_sell_count": pending["signal_sell_count"],
                "entry_signature": signature, "entry_timestamp": int(ev["timestamp"]),
                "entry_t_plus": t, "entry_delay_seconds": delay, "stake_usd": STAKE_USD,
                "entry_price_sol": price, "entry_fill_price_sol": price * (1.0 + ENTRY_SLIPPAGE),
                "last_price_sol": price, "last_price_timestamp": int(ev["timestamp"]),
            }
            self.cluster_pending.pop(c.mint, None)
            self.cluster_positions[c.mint] = fill
            self.j.write("sniper_cluster_entries", fill)
            self.j.write("sniper_cluster_decisions", {
                "mint": c.mint, "decision": "accepted_multi_buyer_signal_transaction",
                "signal_transaction_buyer_count": buyer_count,
                "signal_transaction_buy_count": pending["signal_buy_count"],
                "signal_transaction_sell_count": pending["signal_sell_count"],
            })
            return

        if side_buy and signature != c.create_signature and c.first_buy_signature is None:
            if trader and trader == c.creator:
                return
            self.cluster_pending[c.mint] = {
                "signal_signature": signature,
                "signal_timestamp": int(ev["timestamp"]),
                "signal_wallet": trader,
                "signal_buyers": {trader} if trader else set(),
                "signal_buy_count": 1,
                "signal_sell_count": 0,
            }


    def _cluster_portfolio_process(self, c: Launch, ev: dict, signature: str, price: float, t: int):
        """Multi-buyer strategy with one shared open paper position across all mints."""
        side_buy = bool(ev.get("is_buy"))
        trader = ev.get("user")
        pos = self.cluster_portfolio_position
        if pos and pos["mint"] == c.mint:
            if signature == pos["entry_signature"]:
                return
            pos["last_price_sol"] = price
            pos["last_price_timestamp"] = int(ev["timestamp"])
            move = price / pos["entry_price_sol"] - 1.0
            held = int(ev["timestamp"]) - pos["entry_timestamp"]
            reason = "take_profit" if move >= TAKE_PROFIT else "stop_loss" if move <= -STOP_LOSS else "time_cap" if held >= MAX_HOLD_SECONDS else None
            if reason:
                self._close_cluster_portfolio(price, int(ev["timestamp"]), t, signature, reason, 0)
            return

        pending = self.cluster_portfolio_pending.get(c.mint)
        if pending:
            if signature == pending["signal_signature"]:
                if side_buy and trader and trader != c.creator:
                    pending["signal_buyers"].add(trader)
                    pending["signal_buy_count"] += 1
                elif not side_buy:
                    pending["signal_sell_count"] += 1
                return
            delay = int(ev["timestamp"]) - pending["signal_timestamp"]
            if delay > ENTRY_CONFIRM_SECONDS:
                self.cluster_portfolio_pending.pop(c.mint, None)
                self.j.write("sniper_cluster_portfolio_decisions", {
                    "mint": c.mint, "decision": "expired_no_following_transaction",
                    "delay_seconds": delay,
                    "signal_transaction_buyer_count": len(pending["signal_buyers"]),
                })
                return
            buyer_count = len(pending["signal_buyers"])
            if buyer_count < 2:
                self.cluster_portfolio_pending.pop(c.mint, None)
                self.j.write("sniper_cluster_portfolio_decisions", {
                    "mint": c.mint, "decision": "rejected_single_buyer_signal_transaction",
                    "signal_transaction_buyer_count": buyer_count,
                })
                return
            if self.cluster_portfolio_position is not None:
                self.cluster_portfolio_pending.pop(c.mint, None)
                self.j.write("sniper_cluster_portfolio_decisions", {
                    "mint": c.mint, "decision": "rejected_portfolio_busy",
                    "signal_transaction_buyer_count": buyer_count,
                    "occupied_mint": self.cluster_portfolio_position["mint"],
                })
                return
            fill = {
                "mint": c.mint, "symbol": c.symbol, "signal_wallet": pending["signal_wallet"],
                "signal_signature": pending["signal_signature"], "signal_timestamp": pending["signal_timestamp"],
                "signal_transaction_buyer_count": buyer_count,
                "signal_transaction_buy_count": pending["signal_buy_count"],
                "signal_transaction_sell_count": pending["signal_sell_count"],
                "entry_signature": signature, "entry_timestamp": int(ev["timestamp"]),
                "entry_t_plus": t, "entry_delay_seconds": delay, "stake_usd": STAKE_USD,
                "entry_price_sol": price, "entry_fill_price_sol": price * (1.0 + ENTRY_SLIPPAGE),
                "last_price_sol": price, "last_price_timestamp": int(ev["timestamp"]),
            }
            self.cluster_portfolio_pending.pop(c.mint, None)
            self.cluster_portfolio_position = fill
            self.j.write("sniper_cluster_portfolio_entries", fill)
            self.j.write("sniper_cluster_portfolio_decisions", {
                "mint": c.mint, "decision": "accepted_multi_buyer_signal_transaction",
                "signal_transaction_buyer_count": buyer_count,
            })
            return

        if side_buy and signature != c.create_signature and c.first_buy_signature is None:
            if trader and trader == c.creator:
                return
            self.cluster_portfolio_pending[c.mint] = {
                "signal_signature": signature, "signal_timestamp": int(ev["timestamp"]),
                "signal_wallet": trader, "signal_buyers": {trader} if trader else set(),
                "signal_buy_count": 1, "signal_sell_count": 0,
            }

    def _close_cluster_portfolio(self, price: float, timestamp: int, t_plus: int,
                                 signature: str, reason: str, stale_seconds: int):
        p = self.cluster_portfolio_position
        if not p:
            return
        exit_fill = price * (1.0 - EXIT_SLIPPAGE)
        net_mult = (exit_fill / p["entry_fill_price_sol"]) * ((1.0 - FEE_RATE) ** 2)
        net_pnl = p["stake_usd"] * (net_mult - 1.0) - ROUND_TRIP_GAS_USD
        self.j.write("sniper_cluster_portfolio_trades", {
            **p, "exit_price_sol": price, "exit_fill_price_sol": exit_fill,
            "exit_timestamp": timestamp, "exit_t_plus": t_plus, "exit_signature": signature,
            "exit_reason": reason, "hold_seconds": timestamp - p["entry_timestamp"],
            "market_move_at_exit": round(price / p["entry_price_sol"] - 1.0, 6),
            "net_pnl_usd": round(net_pnl, 6), "exit_price_stale_seconds": stale_seconds,
        })
        self.cluster_portfolio_position = None

    def _close_shadow(self, mint: str, price: float, timestamp: int, t_plus: int,
                      signature: str, reason: str, stale_seconds: int):
        p = self.shadow_positions.pop(mint, None)
        if not p:
            return
        exit_fill = price * (1.0 - EXIT_SLIPPAGE)
        net_mult = (exit_fill / p["entry_fill_price_sol"]) * ((1.0 - FEE_RATE) ** 2)
        net_pnl = p["stake_usd"] * (net_mult - 1.0) - ROUND_TRIP_GAS_USD
        self.j.write("sniper_shadow_trades", {
            **p, "exit_price_sol": price, "exit_fill_price_sol": exit_fill,
            "exit_timestamp": timestamp, "exit_t_plus": t_plus, "exit_signature": signature,
            "exit_reason": reason, "hold_seconds": timestamp - p["entry_timestamp"],
            "market_move_at_exit": round(price / p["entry_price_sol"] - 1.0, 6),
            "net_pnl_usd": round(net_pnl, 6), "exit_price_stale_seconds": stale_seconds,
        })


    def _close_cluster(self, mint: str, price: float, timestamp: int, t_plus: int,
                       signature: str, reason: str, stale_seconds: int):
        p = self.cluster_positions.pop(mint, None)
        if not p:
            return
        exit_fill = price * (1.0 - EXIT_SLIPPAGE)
        net_mult = (exit_fill / p["entry_fill_price_sol"]) * ((1.0 - FEE_RATE) ** 2)
        net_pnl = p["stake_usd"] * (net_mult - 1.0) - ROUND_TRIP_GAS_USD
        self.j.write("sniper_cluster_trades", {
            **p, "exit_price_sol": price, "exit_fill_price_sol": exit_fill,
            "exit_timestamp": timestamp, "exit_t_plus": t_plus, "exit_signature": signature,
            "exit_reason": reason, "hold_seconds": timestamp - p["entry_timestamp"],
            "market_move_at_exit": round(price / p["entry_price_sol"] - 1.0, 6),
            "net_pnl_usd": round(net_pnl, 6), "exit_price_stale_seconds": stale_seconds,
        })

    def timer_tick(self, now: float | None = None):
        """Apply max-hold exits even if a token receives no further transactions."""
        now = time.time() if now is None else now
        self.four_lane_observer.timer_tick(int(now * 1000))
        self.tx_lane.timer_tick(now)
        self.v2_lane.timer_tick(now)
        self.v3_lane.timer_tick(now)
        if self.position:
            p = self.position
            if now - p["entry_timestamp"] >= MAX_HOLD_SECONDS and p.get("last_price_sol"):
                self._close_baseline_time_cap(max(0, int(now - p.get("last_price_timestamp", now))), int(now))
        for mint, pending in list(self.shadow_pending.items()):
            if now - pending["signal_timestamp"] > ENTRY_CONFIRM_SECONDS:
                self.shadow_pending.pop(mint, None)
                self.j.write("sniper_shadow_decisions", {
                    "mint": mint, "decision": "expired_no_following_trade",
                    "delay_seconds": int(now - pending["signal_timestamp"]),
                })
        for mint, p in list(self.shadow_positions.items()):
            if now - p["entry_timestamp"] >= MAX_HOLD_SECONDS and p.get("last_price_sol"):
                stale = max(0, int(now - p.get("last_price_timestamp", now)))
                self._close_shadow(mint, p["last_price_sol"], int(now), 0, "timer", "time_cap_timer", stale)
        for mint, pending in list(self.cluster_portfolio_pending.items()):
            if now - pending["signal_timestamp"] > ENTRY_CONFIRM_SECONDS:
                self.cluster_portfolio_pending.pop(mint, None)
                self.j.write("sniper_cluster_portfolio_decisions", {
                    "mint": mint, "decision": "expired_no_following_transaction",
                    "delay_seconds": int(now - pending["signal_timestamp"]),
                    "signal_transaction_buyer_count": len(pending["signal_buyers"]),
                })
        if self.cluster_portfolio_position:
            p = self.cluster_portfolio_position
            if now - p["entry_timestamp"] >= MAX_HOLD_SECONDS and p.get("last_price_sol"):
                stale = max(0, int(now - p.get("last_price_timestamp", now)))
                self._close_cluster_portfolio(p["last_price_sol"], int(now), 0, "timer", "time_cap_timer", stale)
        self.cluster_wallet_guard.timer_tick(now)
        for lane in self.latency_lanes:
            lane.timer_tick(now)
        for mint, pending in list(self.cluster_pending.items()):
            if now - pending["signal_timestamp"] > ENTRY_CONFIRM_SECONDS:
                self.cluster_pending.pop(mint, None)
                self.j.write("sniper_cluster_decisions", {
                    "mint": mint, "decision": "expired_no_following_transaction",
                    "delay_seconds": int(now - pending["signal_timestamp"]),
                    "signal_transaction_buyer_count": len(pending["signal_buyers"]),
                })
        for mint, p in list(self.cluster_positions.items()):
            if now - p["entry_timestamp"] >= MAX_HOLD_SECONDS and p.get("last_price_sol"):
                stale = max(0, int(now - p.get("last_price_timestamp", now)))
                self._close_cluster(mint, p["last_price_sol"], int(now), 0, "timer", "time_cap_timer", stale)
        self._persist_state()

    def _close_baseline_time_cap(self, stale_seconds: int, timestamp: int):
        p = self.position
        if not p:
            return
        price = p["last_price_sol"]
        exit_fill = price * (1.0 - EXIT_SLIPPAGE)
        net_mult = (exit_fill / p["entry_fill_price_sol"]) * ((1.0 - FEE_RATE) ** 2)
        net_pnl = p["stake_usd"] * (net_mult - 1.0) - ROUND_TRIP_GAS_USD
        self.wallet += net_pnl
        rec = {**p, "exit_price_sol": price, "exit_fill_price_sol": exit_fill,
               "exit_timestamp": timestamp, "exit_t_plus": None, "exit_signature": "timer",
               "exit_reason": "time_cap_timer", "hold_seconds": int(timestamp - p["entry_timestamp"]),
               "gross_return": round(net_mult - 1.0, 6), "net_pnl_usd": round(net_pnl, 6),
               "wallet_after_usd": round(self.wallet, 6), "market_move_at_exit": round(price / p["entry_price_sol"] - 1.0, 6),
               "exit_price_stale_seconds": stale_seconds, "entry_slippage": ENTRY_SLIPPAGE,
               "exit_slippage": EXIT_SLIPPAGE, "fee_rate_each_side": FEE_RATE,
               "round_trip_gas_usd": ROUND_TRIP_GAS_USD}
        self.j.write("sniper_trades", rec)
        self.stats["exits"] += 1
        self.stats["wins" if net_pnl > 0 else "losses"] += 1
        self.j.log(f"SNIPER PAPER TIMER EXIT {p['symbol']} net {net_pnl:+.4f}; last quote stale {stale_seconds}s")
        self.position = None
        self.open_mint = None

    def prune_expired_launches(self):
        """Bound memory: keep each launch through its ten-minute tape window."""
        now = int(time.time())
        for mint, c in list(self.launches.items()):
            if c.entry_pending and c.first_buy_timestamp is not None:
                if now - c.first_buy_timestamp > ENTRY_CONFIRM_SECONDS:
                    c.entry_pending = False
                    c.entry_status = "expired_no_following_trade"
                    self.stats["entries_expired"] += 1
                    self.j.write("sniper_decisions", {
                        "mint": mint, "decision": c.entry_status,
                        "delay_seconds": now - c.first_buy_timestamp,
                    })
            if mint != self.open_mint and now - c.created_at > TAIL_SECONDS:
                self.launches.pop(mint, None)

    async def run(self):
        self.j.log("SNIPER PAPER ONLY: baseline and isolated research lanes; wallet-loss guard is a separate multi-buyer shadow candidate; no signed or live transactions.")
        self.j.log(f"config discovery={DISCOVERY_SECONDS}s tail={TAIL_SECONDS}s fixed_paper_stake={STAKE_USD:.2f} TP={TAKE_PROFIT:.1%} SL={STOP_LOSS:.1%} max_hold={MAX_HOLD_SECONDS}s; v3 shadow TP={V3_TAKE_PROFIT:.1%} max_entry_age={V3_MAX_ENTRY_AGE_SECONDS}s one_entry_per_mint; no loss-based shutdown")
        def feed_telemetry(record):
            self.j.write("sniper_feed_telemetry", record)
            if record.get("status") in ("disconnected", "connected", "duplicate_signature", "notification_without_signature"):
                self.j.log(f"sniper feed telemetry: {record}")
        api_key = os.environ.get("HELIUS_API_KEY", "")
        if not api_key:
            raise RuntimeError("HELIUS_API_KEY is required for confirmed-slot Sniper recovery")
        recovery = ForwardSlotRecovery(
            api_key, self.on_events, telemetry=feed_telemetry,
            max_pending_slots=int(os.environ.get("SNIPER_RECOVERY_MAX_PENDING_SLOTS", "8192")),
            max_fetch_concurrency=int(os.environ.get("SNIPER_RECOVERY_FETCH_CONCURRENCY", "16")),
            max_auto_reconcile_slots=int(os.environ.get("SNIPER_RECOVERY_MAX_AUTO_RECONCILE_SLOTS", "1000")),
            retained_signatures=int(os.environ.get("SNIPER_RECOVERY_RETAINED_SIGNATURES", "500000")),
            retained_slots=int(os.environ.get("SNIPER_RECOVERY_RETAINED_SLOTS", "100000")),
            ledger_path=os.path.join(self.cfg.data_dir, 'sniper_dispatch_ledger.json'),
            coverage_path=os.path.join(self.cfg.data_dir, 'sniper_slot_coverage.json'),
        )
        recovery_task = asyncio.create_task(recovery.run())
        def on_feed_events(events, signature, slot, received_at, source_endpoint=""):
            # Enqueue canonical recovery first so paper strategy work can never
            # delay the recovery pipeline.
            try:
                recovery.enqueue(events, signature, slot, received_at, source_endpoint)
            except Exception as exc:
                self.j.write("sniper_recovery_enqueue_errors", {
                    "signature": str(signature or ""), "slot": slot,
                    "source_endpoint": source_endpoint or "",
                    "error_type": type(exc).__name__, "error": str(exc),
                })
                self.j.log(
                    f"canonical recovery enqueue failed for {signature}: "
                    f"{type(exc).__name__}: {exc}"
                )
            try:
                self.on_processed_events(events, signature, slot, received_at, source_endpoint)
            except Exception as exc:
                self.processed_feed_errors += 1
                self.j.write("sniper_processed_feed_errors", {
                    "signature": str(signature or ""), "slot": slot,
                    "source_endpoint": source_endpoint or "",
                    "error_type": type(exc).__name__, "error": str(exc),
                    "observer_poisoned": self.four_lane_observer.poisoned,
                })
                self.j.log(
                    f"four-lane processed-feed dispatch quarantined for {signature}: "
                    f"{type(exc).__name__}: {exc}"
                )

        feed = Feed(
            self.cfg.feed_ws_urls, on_feed_events, self.j.log,
            on_telemetry=feed_telemetry, include_source_metadata=True,
            on_reconnect=recovery.note_feed_reconnect,
        )
        feed_task = asyncio.create_task(feed.run())
        deadline = self.started + DISCOVERY_SECONDS + TAIL_SECONDS
        recovery_report = {}
        try:
            while time.time() < deadline:
                await asyncio.sleep(1)
                self.timer_tick()
                self.prune_expired_launches()
                self.j.status({
                    "strategy": "wallet_intelligence_flow_sniper_v1", "mode": "paper",
                    "strategy_source_mode": "processed_websocket",
                    "wallet_intelligence_queue_depth": self.wallet_intelligence_queue.qsize(),
                    "elapsed_seconds": round(time.time() - self.started, 1),
                    "discovery_seconds": DISCOVERY_SECONDS, "tail_seconds": TAIL_SECONDS,
                    "wallet_usd": round(self.wallet, 6), "open_mint": self.open_mint,
                    "stats": self.stats, "feeds_last_message": feed.last_msg,
                })
        finally:
            feed_task.cancel()
            await asyncio.gather(feed_task, return_exceptions=True)
            # Drain ordered SQLite worker after feed intake has stopped.
            self._stop_wallet_intelligence_worker()
            # Stop feed intake first, then let confirmed-slot recovery drain
            # its queue and deferred overflow backlog within the graceful buffer.
            stop_task = asyncio.create_task(recovery.stop(
                drain_timeout_seconds=float(os.environ.get("SNIPER_RECOVERY_DRAIN_TIMEOUT_SECONDS", "1800"))
            ))
            try:
                # Do not let an incidental cancellation discard the bounded drain result.
                recovery_report = await asyncio.shield(stop_task)
            except BaseException as exc:
                if not stop_task.done():
                    stop_task.cancel()
                    await asyncio.gather(stop_task, return_exceptions=True)
                # Persist an explicit partial report before propagating interruption.
                recovery_report = recovery.shutdown_report(
                    drain_timed_out=True, interrupted=True,
                    shutdown_error=f"{type(exc).__name__}: {exc}",
                )
                self.j.write("sniper_forward_recovery_shutdown", recovery_report)
                self._persist_state()
                recovery_task.cancel()
                await asyncio.gather(recovery_task, return_exceptions=True)
                raise
            recovery_task.cancel()
            await asyncio.gather(recovery_task, return_exceptions=True)
            self.j.write("sniper_forward_recovery_shutdown", recovery_report)
            # Persist final observer and lane state after recovery has stopped.
            self._persist_state()
            self.j.status({
                "strategy": "wallet_intelligence_flow_sniper_v1", "mode": "paper",
                "strategy_source_mode": "processed_websocket", "wallet_intelligence_queue_depth": 0,
                "wallet_usd": round(self.wallet, 6),
                "stats": self.stats, "shutdown": True, "launches_tracked": len(self.launches),
                "forward_recovery": recovery_report,
                "open_position_at_shutdown": self.position,
                "shadow_positions_at_shutdown": list(self.shadow_positions.values()),
                "cluster_positions_at_shutdown": list(self.cluster_positions.values()),
                "cluster_portfolio_position_at_shutdown": self.cluster_portfolio_position,
                "cluster_wallet_guard_position_at_shutdown": self.cluster_wallet_guard.position,
                "cluster_wallet_guard_locked_wallet_count": len(self.cluster_wallet_guard.locked_wallets),
                "latency_lane_positions_at_shutdown": {
                    lane.prefix: lane.position for lane in self.latency_lanes
                },
                "latency_lane_locked_wallet_counts": {
                    lane.prefix: len(lane.locked_wallets) for lane in self.latency_lanes
                },
                "four_lane_observer_at_shutdown": {
                    "source_mode": "processed_websocket",
                    "max_feed_age_seconds": MAX_FEED_AGE_SECONDS,
                    "stale_transaction_skips": self.stale_transaction_skips,
                    "processed_feed_stale_skips": self.processed_feed_stale_skips,
                    "processed_feed_out_of_order_skips": self.processed_feed_out_of_order_skips,
                    "processed_feed_errors": self.processed_feed_errors,
                    "observer_poisoned": self.four_lane_observer.poisoned,
                    "sequence": self.four_lane_observer.sequence,
                    "last_slot": self.four_lane_observer.last_slot,
                    "last_received_ms": self.four_lane_observer.last_received_ms,
                    "applied_transactions": self.four_lane_observer.coordinator.applied_transactions,
                    "duplicate_transactions": self.four_lane_observer.coordinator.duplicate_transactions,
                    "conflicts": self.four_lane_observer.coordinator.conflicts,
                    "lanes": {
                        lane: self.four_lane_observer.coordinator.wallets[lane].summary()
                        for lane in self.four_lane_observer.REQUIRED_LANES
                    },
                },
                "transaction_lane_position_at_shutdown": self.tx_lane.position,
                "transaction_lane_pending_count_at_shutdown": len(self.tx_lane.pending),
                "high_conviction_position_at_shutdown": self.v2_lane.position,
                "high_conviction_pending_count_at_shutdown": len(self.v2_lane.pending),
                "high_conviction_v3_position_at_shutdown": self.v3_lane.position,
                "high_conviction_v3_pending_count_at_shutdown": len(self.v3_lane.pending),
            })
            self.j.log("SNIPER shutdown; all observed launch trades have been written to the research tape.")


def main():
    cfg = Config.from_env()
    asyncio.run(Sniper(cfg).run())


if __name__ == "__main__":
    main()
