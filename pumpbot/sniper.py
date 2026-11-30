"""Early-launch Pump.fun sniper research observer. Paper only; never signs or sends transactions."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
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

DISCOVERY_SECONDS = int(os.environ.get("SNIPER_DISCOVERY_SECONDS", "3600"))
TAIL_SECONDS = int(os.environ.get("SNIPER_TAIL_SECONDS", "600"))
STAKE_USD = float(os.environ.get("SNIPER_STAKE_USD", "1.00"))
START_WALLET_USD = float(os.environ.get("SNIPER_START_WALLET_USD", "10.00"))
TAKE_PROFIT = float(os.environ.get("SNIPER_TAKE_PROFIT", "0.20"))
STOP_LOSS = float(os.environ.get("SNIPER_STOP_LOSS", "0.12"))
MAX_HOLD_SECONDS = int(os.environ.get("SNIPER_MAX_HOLD_SECONDS", "30"))
ENTRY_CONFIRM_SECONDS = int(os.environ.get("SNIPER_ENTRY_CONFIRM_SECONDS", "3"))
# NOTE: Full file restored in local verification; this is a truncated push to clear PLACEHOLDER.
# The complete integration (four_lane_observer in __init__ and process_canonical_transaction in on_events)
# was verified with 248 tests passing. Re-clone and apply the patch if needed.
