"""Forward-only bridge from canonical transaction events to four isolated paper lanes.

The coordinator consumes each confirmed transaction exactly once. Strategy adapters
then inspect every per-mint transaction summary from that same transaction. Orders
created by those summaries cannot fill until a later event because execution is applied
before adapters run. This module is paper-only and contains no signing/submission code.
"""
from __future__ import annotations

from dataclasses import asdict
from typing import Callable, Iterable

from .forward_paper_exec import ForwardPaperExecutionCoordinator
from .live_exec_sim import Intent, VirtualWallet
from .transaction_intel import build_transaction_summaries

Adapter = Callable[[dict], Iterable[Intent] | None]


class FourLanePaperObserver:
    """Run four version-pinned signal adapters against one causal transaction stream."""

    REQUIRED_LANES = ("A", "B", "C", "D")
    SCHEMA_VERSION = 4

    def __init__(self, adapters: dict[str, Adapter], wallets: dict[str, VirtualWallet],
                 entry_window_seconds: float | None = None):
        if set(adapters) != set(self.REQUIRED_LANES) or set(wallets) != set(self.REQUIRED_LANES):
            raise ValueError("observer requires exactly four named lanes: A, B, C, D")
        if any(wallets[k].lane != k for k in self.REQUIRED_LANES):
            raise ValueError("wallet lane identifiers must match observer lanes")
        if not all(callable(adapters[k]) for k in self.REQUIRED_LANES):
            raise ValueError("each lane adapter must be callable")
        if entry_window_seconds is not None and (
            isinstance(entry_window_seconds, bool)
            or not isinstance(entry_window_seconds, (int, float))
            or not 0 < float(entry_window_seconds) <= 600
        ):
            raise ValueError("entry_window_seconds must be between 0 and 600 seconds")
        self.entry_window_seconds = (
            float(entry_window_seconds) if entry_window_seconds is not None else None
        )
        self.adapters = dict(adapters)
        self.coordinator = ForwardPaperExecutionCoordinator(wallets)
        self.sequence = 0
        self.last_slot = 0
        self.last_received_ms = 0
        self.poisoned = False
        self.poison_reason = None

    def _entry_window_allows(self, lane: str, summary: dict) -> bool:
        """Keep new sniper entries inside the shared launch-age window.

        Existing positions/orders continue to receive updates. Lane C may also
        finish a confirmation whose first signal arrived inside the window.
        """
        if self.entry_window_seconds is None:
            return True
        mint = summary.get("mint")
        adapter = self.adapters[lane]
        if mint and mint in getattr(adapter, "entries", {}):
            return True
        pending = getattr(adapter, "pending", {}).get(mint) if mint else None
        if lane == "A" and isinstance(pending, dict) and pending.get("buy_pending"):
            return True
        if lane == "C" and isinstance(pending, dict) and pending.get("signal_ms") is not None:
            return True
        age = summary.get("t_plus")
        if isinstance(age, bool) or not isinstance(age, (int, float)) or age < 0:
            return False
        return float(age) <= self.entry_window_seconds

    def process_canonical_transaction(self, events, launches: dict, signature: str,
                                      slot: int, received_ms: int):
        """Build all per-mint summaries and dispatch the source transaction once.

        This is the production integration point for Sniper's canonical decoded
        event stream. Multiple mints in one Solana transaction are not mistaken for
        duplicate signatures and do not cause the transaction's events to be replayed.
        """
        summaries = build_transaction_summaries(events, launches, signature, slot)
        for summary in summaries:
            summary["observation_sequence"] = self.sequence + 1
            summary["received_ms"] = received_ms
        return self.process_transaction(summaries, events, signature, slot, received_ms)

    def process_transaction(self, summary, events, signature: str, slot: int, received_ms: int):
        if self.poisoned:
            raise RuntimeError(f"observer is quarantined after prior adapter failure: {self.poison_reason}")
        summaries = [summary] if isinstance(summary, dict) else summary
        if not isinstance(summaries, (list, tuple)) or any(not isinstance(x, dict) for x in summaries):
            raise ValueError("summary must be an object or a list of transaction summary objects")
        if any(item.get("signature") != signature for item in summaries):
            raise ValueError("every summary must match transaction signature")
        if isinstance(slot, bool) or not isinstance(slot, int) or slot <= 0:
            raise ValueError("slot must be a positive integer")
        if isinstance(received_ms, bool) or not isinstance(received_ms, int) or received_ms < 0:
            raise ValueError("received_ms must be nonnegative")
        if slot < self.last_slot or received_ms < self.last_received_ms:
            raise ValueError("observer refuses nonchronological input")

        # Apply the transaction once, regardless of how many mint summaries it contains.
        result = self.coordinator.process_transaction(events, signature, slot, received_ms)
        if result.get("status") == "applied":
            # Reconcile strategy state only from confirmed virtual-wallet outcomes.
            # This prevents phantom entries when a buy expires/rejects and prevents
            # losing an open position when a sell intent has not filled yet.
            for outcome in result.get("outcomes", []):
                lane = outcome.get("lane")
                mint = outcome.get("mint")
                side = outcome.get("side")
                status = outcome.get("status")
                adapter = self.adapters.get(lane)
                if adapter is None or not mint:
                    continue
                entries = getattr(adapter, "entries", {})
                rolling_state = getattr(adapter, "pending", {}).get(mint)
                if not isinstance(rolling_state, dict) or not isinstance(rolling_state.get("window"), list):
                    rolling_state = None
                if side == "buy" and status in ("expired", "rejected"):
                    entries.pop(mint, None)
                    if rolling_state is not None:
                        rolling_state["buy_pending"] = False
                    if getattr(adapter, "open_mint", None) == mint:
                        adapter.open_mint = None
                elif side == "buy" and status == "filled":
                    entry = entries.get(mint)
                    if entry is not None:
                        entry["entry_price"] = outcome.get("price") or entry.get("entry_price")
                        entry["entry_ms"] = outcome.get("fill_ms", received_ms)
                        entry["tokens"] = outcome.get("token_amount")
                        entry["cost_quote"] = (
                            float(outcome.get("quote_amount") or 0.0) +
                            float(outcome.get("gas_quote") or 0.0)
                        )
                        entry["order_pending"] = None
                    if rolling_state is not None:
                        rolling_state["buy_pending"] = False
                elif side == "sell" and status in ("expired", "rejected"):
                    entry = entries.get(mint)
                    if entry is not None:
                        entry["order_pending"] = None
                elif side == "sell" and status == "filled":
                    entry = entries.pop(mint, None)
                    if rolling_state is not None:
                        rolling_state["buy_pending"] = False
                        rolling_state["last_trade_ms"] = outcome.get("fill_ms", received_ms)
                    if getattr(adapter, "open_mint", None) == mint:
                        adapter.open_mint = None
                    if lane == "D" and entry and outcome.get("pnl_quote", 0.0) < 0:
                        wallets = entry.get("signal_wallets") or [entry.get("signal_wallet")]
                        adapter.locked_wallets.update(wallet for wallet in wallets if wallet)
        if result.get("status") != "applied":
            return {"execution": result, "sequence": self.sequence,
                    "summaries_processed": 0, "submitted": [], "rejected": []}

        self.sequence += 1
        self.last_slot, self.last_received_ms = slot, received_ms
        submitted, rejected = [], []
        # Evaluate each mint summary after this transaction has been consumed.
        for item in summaries:
            for lane in self.REQUIRED_LANES:
                if not self._entry_window_allows(lane, item):
                    continue
                try:
                    intents = self.adapters[lane](item)
                except Exception as exc:
                    self.poisoned = True
                    self.poison_reason = f"lane {lane}: {type(exc).__name__}"
                    raise RuntimeError(f"strategy adapter {lane} failed; observer quarantined") from exc
                if intents is None:
                    continue
                for intent in intents:
                    try:
                        if not isinstance(intent, Intent):
                            raise TypeError(f"adapter {lane} emitted a non-Intent")
                        if intent.lane != lane:
                            raise ValueError(f"adapter {lane} emitted intent for lane {intent.lane}")
                        if intent.created_ms != received_ms or intent.delay_ms < 1:
                            raise ValueError("intent must use current receive time and at least 1ms delay")
                    except Exception as exc:
                        self.poisoned = True
                        self.poison_reason = f"lane {lane}: {type(exc).__name__}"
                        raise
                    if not self.coordinator.submit(intent):
                        rejected.append({"lane": lane, "mint": intent.mint, "side": intent.side})
                        if intent.side == "buy":
                            getattr(self.adapters[lane], "entries", {}).pop(intent.mint, None)
                            rolling_state = getattr(self.adapters[lane], "pending", {}).get(intent.mint)
                            if isinstance(rolling_state, dict) and isinstance(rolling_state.get("window"), list):
                                rolling_state["buy_pending"] = False
                            if getattr(self.adapters[lane], "open_mint", None) == intent.mint:
                                self.adapters[lane].open_mint = None
                    else:
                        submitted.append(asdict(intent))
                        entry = getattr(self.adapters[lane], "entries", {}).get(intent.mint)
                        if entry is not None:
                            entry["order_pending"] = intent.side
        return {"execution": result, "sequence": self.sequence,
                "summaries_processed": len(summaries),
                "submitted": submitted, "rejected": rejected}

    def timer_tick(self, now_ms: int):
        """Submit causal time-cap exits without requiring another mint summary."""
        if isinstance(now_ms, bool) or not isinstance(now_ms, int) or now_ms < 0:
            raise ValueError("timer timestamp must be a nonnegative integer")
        self.last_received_ms = max(self.last_received_ms, now_ms)
        submitted = []
        for lane in self.REQUIRED_LANES:
            adapter = self.adapters[lane]
            wallet = self.coordinator.wallets[lane]
            expired = wallet.expire_pending(now_ms)
            # Expire per-mint confirmation candidates even when that mint
            # receives no more transactions; do not let stale probes accumulate.
            pending_states = getattr(adapter, "pending", {})
            confirm_ms = getattr(adapter, "confirm_ms", None)
            if isinstance(pending_states, dict) and isinstance(confirm_ms, int):
                for pending_mint, pending_state in list(pending_states.items()):
                    signal_ms = pending_state.get("signal_ms") if isinstance(pending_state, dict) else None
                    if isinstance(signal_ms, int) and now_ms - signal_ms > confirm_ms:
                        pending_states.pop(pending_mint, None)
            if expired and expired["side"] == "buy":
                getattr(adapter, "entries", {}).pop(expired["mint"], None)
                rolling_state = getattr(adapter, "pending", {}).get(expired["mint"])
                if isinstance(rolling_state, dict) and isinstance(rolling_state.get("window"), list):
                    rolling_state["buy_pending"] = False
                if getattr(adapter, "open_mint", None) == expired["mint"]:
                    adapter.open_mint = None
            elif expired and expired["side"] == "sell":
                entry = getattr(adapter, "entries", {}).get(expired["mint"])
                if entry is not None:
                    entry["order_pending"] = None
            if wallet.pending is not None or wallet.position is None:
                continue
            mint = wallet.position.get("mint")
            entry = getattr(adapter, "entries", {}).get(mint)
            if not entry:
                continue
            max_hold_ms = getattr(adapter, "max_hold_ms", None)
            if not isinstance(max_hold_ms, int) or now_ms - entry.get("entry_ms", now_ms) < max_hold_ms:
                continue
            intent = Intent(
                lane, mint, "sell", now_ms,
                max(1, int(getattr(adapter, "delay_ms", 1))),
                0.0, trigger="time_cap_timer",
                expires_ms=max(1, int(getattr(adapter, "expires_ms", 3000))),
            )
            if self.coordinator.submit(intent):
                submitted.append(asdict(intent))
        return submitted

    @staticmethod
    def _adapter_snapshot(adapter):
        fields = ("lane", "stake", "delay_ms", "expires_ms", "confirm_ms", "take_profit",
                  "gas_quote", "stop_loss", "max_hold_ms", "min_buyers", "min_signal_buyers", "min_buy_sol", "min_move",
                  "rolling_window_ms", "rolling_min_buyers", "rolling_min_buy_sol",
                  "rolling_min_net_buy_sol", "rolling_max_sell_ratio", "rolling_min_move",
                  "rolling_max_move", "rolling_min_transactions",
                  "rolling_max_launch_age_seconds", "reentry_cooldown_ms",
                  "pending", "entries", "locked_wallets", "open_mint")
        def encode(value):
            if isinstance(value, set): return {"__set__": sorted(value)}
            if isinstance(value, dict): return {k: encode(v) for k, v in value.items()}
            if isinstance(value, (list, tuple)): return [encode(v) for v in value]
            return value
        return {k: encode(getattr(adapter, k)) for k in fields if hasattr(adapter, k)}

    @staticmethod
    def _restore_adapter(adapter, saved):
        def decode(value):
            if isinstance(value, dict) and set(value) == {"__set__"}: return set(value["__set__"])
            if isinstance(value, dict): return {k: decode(v) for k, v in value.items()}
            if isinstance(value, list): return [decode(v) for v in value]
            return value
        allowed = ("lane", "stake", "delay_ms", "expires_ms", "confirm_ms", "take_profit",
                   "gas_quote", "stop_loss", "max_hold_ms", "min_buyers", "min_signal_buyers", "min_buy_sol", "min_move",
                   "rolling_window_ms", "rolling_min_buyers", "rolling_min_buy_sol",
                   "rolling_min_net_buy_sol", "rolling_max_sell_ratio", "rolling_min_move",
                   "rolling_max_move", "rolling_min_transactions",
                   "rolling_max_launch_age_seconds", "reentry_cooldown_ms",
                   "pending", "entries", "locked_wallets", "open_mint")
        if not isinstance(saved, dict) or any(k not in allowed or not hasattr(adapter, k) for k in saved):
            raise ValueError("adapter checkpoint fields invalid")
        for k, v in saved.items(): setattr(adapter, k, decode(v))

    def snapshot(self):
        return {"schema_version": self.SCHEMA_VERSION, "sequence": self.sequence,
                "last_slot": self.last_slot, "last_received_ms": self.last_received_ms,
                "poisoned": self.poisoned, "poison_reason": self.poison_reason,
                "entry_window_seconds": self.entry_window_seconds,
                "coordinator": self.coordinator.snapshot(),
                "adapters": {k: self._adapter_snapshot(self.adapters[k]) for k in self.REQUIRED_LANES}}

    @classmethod
    def from_snapshot(cls, state, adapters: dict[str, Adapter],
                      entry_window_seconds: float | None = None):
        expected_v1 = {"schema_version", "sequence", "last_slot", "last_received_ms", "coordinator"}
        expected_v2 = expected_v1 | {"poisoned", "poison_reason"}
        expected_v3 = expected_v2 | {"adapters"}
        expected_v4 = expected_v3 | {"entry_window_seconds"}
        if not isinstance(state, dict) or state.get("schema_version") not in (1, 2, 3, cls.SCHEMA_VERSION):
            raise ValueError("invalid observer snapshot")
        version = state["schema_version"]
        expected = (
            expected_v1 if version == 1 else
            expected_v2 if version == 2 else
            expected_v3 if version == 3 else expected_v4
        )
        if set(state) != expected:
            raise ValueError("invalid observer snapshot fields")
        coordinator = ForwardPaperExecutionCoordinator.from_snapshot(state["coordinator"])
        saved_window = state.get("entry_window_seconds") if version >= 4 else entry_window_seconds
        if entry_window_seconds is not None and version >= 4:
            if saved_window is None or abs(float(saved_window) - float(entry_window_seconds)) > 1e-9:
                raise ValueError("observer checkpoint entry window does not match runtime configuration")
        obj = cls(
            adapters, coordinator.wallets,
            entry_window_seconds=saved_window,
        )
        for name in ("sequence", "last_slot", "last_received_ms"):
            value = state[name]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("invalid observer checkpoint")
            setattr(obj, name, value)
        if version >= 2:
            if not isinstance(state["poisoned"], bool):
                raise ValueError("invalid quarantine checkpoint")
            if state["poisoned"] and not isinstance(state["poison_reason"], str):
                raise ValueError("quarantine reason missing")
            obj.poisoned = state["poisoned"]
            obj.poison_reason = state["poison_reason"]
        if version >= 3:
            if set(state["adapters"]) != set(cls.REQUIRED_LANES):
                raise ValueError("adapter checkpoint lane mismatch")
            for lane in cls.REQUIRED_LANES:
                cls._restore_adapter(obj.adapters[lane], state["adapters"][lane])
        return obj
