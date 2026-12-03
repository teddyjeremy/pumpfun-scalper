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
    SCHEMA_VERSION = 5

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
        self.diagnostics = {
            lane: {"summaries_seen": 0, "entry_window_blocked": 0,
                   "adapter_no_intent": 0, "entry_signals_emitted": 0,
                   "exit_signals_emitted": 0, "orders_submitted": 0,
                   "orders_rejected": 0, "buy_fills": 0, "sell_fills": 0,
                   "buy_expired": 0, "sell_expired": 0,
                   "buy_execution_rejected": 0, "sell_execution_rejected": 0,
                   "gate_rejections": {}, "states": {}}
            for lane in self.REQUIRED_LANES
        }

    def _diag_count(self, lane: str, bucket: str, key: str | None = None):
        stats = self.diagnostics[lane]
        if key is None:
            stats[bucket] = int(stats.get(bucket, 0)) + 1
        else:
            counts = stats.setdefault(bucket, {})
            counts[key] = int(counts.get(key, 0)) + 1

    def _diagnose_no_intent(self, lane: str, summary: dict, adapter,
                            pending_before: dict | None) -> str:
        """Classify the first observable no-entry gate without changing decisions."""
        mint = summary.get("mint")
        wallet = self.coordinator.wallets[lane]
        pending = getattr(adapter, "pending", {})
        entries = getattr(adapter, "entries", {})
        buyers = int(summary.get("buyer_count") or 0)
        buy_sol = float(summary.get("buy_sol") or 0.0)
        net = float(summary.get("net_buy_sol") or 0.0)
        creator_sell = bool(summary.get("creator_sell"))
        required_attribute = {
            "A": "rolling_max_launch_age_seconds",
            "B": "min_buyers",
            "C": "min_signal_buyers",
            "D": "rolling_max_launch_age_seconds",
        }[lane]
        if not hasattr(adapter, required_attribute):
            return "adapter_returned_no_intent"

        if lane == "A":
            state = pending.get(mint, {}) if mint else {}
            if getattr(adapter, "open_mint", None) == mint:
                return "exit_monitoring_or_buy_pending"
            if getattr(adapter, "open_mint", None) is not None:
                return "portfolio_position_open"
            if state.get("buy_pending"):
                return "buy_order_pending"
            last_trade = int(state.get("last_trade_ms") or 0)
            received = int(summary.get("received_ms") or 0)
            if last_trade and received - last_trade < adapter.reentry_cooldown_ms:
                return "reentry_cooldown"
            age = summary.get("t_plus")
            if age is None:
                return "launch_age_missing"
            if int(age) > adapter.rolling_max_launch_age_seconds:
                return "launch_age_over_lane_limit"
            window = state.get("window") or []
            if len(window) < adapter.rolling_min_transactions:
                return "rolling_window_too_few_transactions"
            buyer_set, gross, net_flow, sells = set(), 0.0, 0.0, 0.0
            creator_buy_seen = creator_sell_seen = False
            for event in window:
                buyer_set.update(event.get("buyers") or [])
                gross += float(event.get("buy_sol") or 0.0)
                net_flow += float(event.get("net_buy_sol") or 0.0)
                sells += float(event.get("sell_sol") or 0.0)
                creator_buy_seen |= bool(event.get("creator_buy"))
                creator_sell_seen |= bool(event.get("creator_sell"))
            first_price = next((float(x.get("first_price") or x.get("final_price") or 0)
                                for x in window
                                if float(x.get("first_price") or x.get("final_price") or 0) > 0), 0)
            current_price = float(summary.get("final_price_sol") or 0)
            move = current_price / first_price - 1 if first_price > 0 and current_price > 0 else None
            if len(buyer_set) < adapter.rolling_min_buyers: return "rolling_unique_buyers_below_minimum"
            if gross < adapter.rolling_min_buy_sol: return "rolling_gross_buy_below_minimum"
            if net_flow < adapter.rolling_min_net_buy_sol: return "rolling_net_buy_below_minimum"
            if creator_buy_seen: return "creator_buy_in_rolling_window"
            if creator_sell_seen: return "creator_sell_in_rolling_window"
            if gross <= 0 or sells / gross > adapter.rolling_max_sell_ratio: return "rolling_sell_ratio_over_maximum"
            if move is None: return "rolling_price_move_unavailable"
            if move < adapter.rolling_min_move: return "rolling_price_move_below_minimum"
            if move > adapter.rolling_max_move: return "rolling_price_move_above_maximum"
            return "no_entry_intent_after_gates"

        if lane == "B":
            if wallet.pending is not None: return "wallet_order_already_pending"
            if wallet.position is not None or entries: return "wallet_position_already_open"
            if mint in pending and isinstance(pending[mint], dict) and pending[mint].get("signal_ms") is not None:
                return "candidate_recorded_but_no_confirmation_path"
            if buyers < adapter.min_buyers: return "same_transaction_buyers_below_minimum"
            if buy_sol < adapter.min_buy_sol: return "same_transaction_gross_buy_below_minimum"
            if net <= 0: return "same_transaction_net_flow_not_positive"
            if creator_sell: return "creator_sell_in_signal_transaction"
            return "no_entry_intent_after_gates"

        if lane == "C":
            if mint in entries:
                return "exit_order_pending" if entries[mint].get("order_pending") else "position_open_exit_monitoring"
            is_seed = pending_before is None
            if is_seed:
                if buyers < adapter.min_signal_buyers: return "seed_buyers_below_minimum"
                if buy_sol < adapter.min_buy_sol: return "seed_gross_buy_below_minimum"
                if net <= 0: return "seed_net_flow_not_positive"
                if creator_sell: return "seed_creator_sell_present"
                return "seed_accepted_waiting_for_confirmation" if mint in pending else "seed_not_recorded"
            seed = pending_before or {}
            if int(summary.get("received_ms") or 0) - int(seed.get("signal_ms") or 0) > adapter.confirm_ms:
                return "confirmation_window_expired"
            if int(summary.get("slot") or 0) <= int(seed.get("signal_slot") or 0):
                return "confirmation_not_in_later_slot"
            if buyers < adapter.min_buyers: return "confirmation_buyers_below_minimum"
            if buy_sol < adapter.min_buy_sol: return "confirmation_gross_buy_below_minimum"
            if net <= 0: return "confirmation_net_flow_not_positive"
            if creator_sell: return "confirmation_creator_sell_present"
            signal_price = float(seed.get("signal_price") or 0)
            current_price = float(summary.get("final_price_sol") or 0)
            move = current_price / signal_price - 1 if signal_price > 0 and current_price > 0 else None
            if move is None: return "confirmation_price_move_unavailable"
            if move < adapter.min_move: return "confirmation_price_move_below_minimum"
            return "confirmation_accepted_without_intent"

        if lane == "D":
            if wallet.pending is not None: return "wallet_order_already_pending"
            if getattr(adapter, "open_mint", None) is not None or wallet.position is not None:
                return "portfolio_position_open"
            if mint in pending and isinstance(pending[mint], dict) and pending[mint].get("signal_ms") is not None:
                return "candidate_recorded_but_no_confirmation_path"
            if buyers < adapter.min_buyers: return "same_transaction_buyers_below_minimum"
            if buy_sol < adapter.min_buy_sol: return "same_transaction_gross_buy_below_minimum"
            if net <= 0: return "same_transaction_net_flow_not_positive"
            if creator_sell: return "creator_sell_in_signal_transaction"
            participants = {str(x) for x in (summary.get("buyer_wallets") or []) if x}
            if summary.get("first_buyer_wallet"): participants.add(str(summary["first_buyer_wallet"]))
            if participants.intersection(getattr(adapter, "locked_wallets", set())):
                return "participating_wallet_previously_loss_locked"
            return "no_entry_intent_after_gates"
        return "adapter_returned_no_intent"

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
            for outcome in result.get("outcomes", []):
                lane, side, status = outcome.get("lane"), outcome.get("side"), outcome.get("status")
                if lane in self.diagnostics and side in ("buy", "sell"):
                    if status == "filled":
                        self._diag_count(lane, f"{side}_fills")
                    elif status == "expired":
                        self._diag_count(lane, f"{side}_expired")
                    elif status == "rejected":
                        self._diag_count(lane, f"{side}_execution_rejected")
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
                stats = self.diagnostics[lane]
                stats["summaries_seen"] += 1
                if not self._entry_window_allows(lane, item):
                    self._diag_count(lane, "entry_window_blocked")
                    reason = "launch_age_missing" if item.get("t_plus") is None else "shared_launch_window_closed"
                    self._diag_count(lane, "gate_rejections", reason)
                    continue
                adapter = self.adapters[lane]
                mint = item.get("mint")
                pending_before = getattr(adapter, "pending", {}).get(mint) if mint else None
                pending_before = dict(pending_before) if isinstance(pending_before, dict) else None
                try:
                    intents = adapter(item)
                except Exception as exc:
                    self.poisoned = True
                    self.poison_reason = f"lane {lane}: {type(exc).__name__}"
                    raise RuntimeError(f"strategy adapter {lane} failed; observer quarantined") from exc
                if intents is None:
                    self._diag_count(lane, "adapter_no_intent")
                    reason = self._diagnose_no_intent(lane, item, adapter, pending_before)
                    self._diag_count(lane, "gate_rejections", reason)
                    self._diag_count(lane, "states", reason)
                    continue
                for intent in intents:
                    self._diag_count(lane, "entry_signals_emitted" if intent.side == "buy" else "exit_signals_emitted")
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
                        self._diag_count(lane, "orders_rejected")
                        wallet = self.coordinator.wallets[lane]
                        if wallet.pending is not None: reason = "wallet_order_already_pending"
                        elif intent.side == "buy" and wallet.position is not None: reason = "wallet_position_already_open"
                        elif intent.side == "sell" and wallet.position is None: reason = "wallet_has_no_position_to_sell"
                        elif intent.side == "buy" and intent.amount_quote + wallet.gas_quote > wallet.balance: reason = "wallet_insufficient_virtual_balance"
                        else: reason = "coordinator_rejected_unknown"
                        self._diag_count(lane, "gate_rejections", reason)
                        rejected.append({"lane": lane, "mint": intent.mint, "side": intent.side, "reason": reason})
                        if intent.side == "buy":
                            getattr(self.adapters[lane], "entries", {}).pop(intent.mint, None)
                            rolling_state = getattr(self.adapters[lane], "pending", {}).get(intent.mint)
                            if isinstance(rolling_state, dict) and isinstance(rolling_state.get("window"), list):
                                rolling_state["buy_pending"] = False
                            if getattr(self.adapters[lane], "open_mint", None) == intent.mint:
                                self.adapters[lane].open_mint = None
                    else:
                        self._diag_count(lane, "orders_submitted")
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
                        expiry_reason = (
                            "confirmation_window_expired_timer" if lane == "C"
                            else "candidate_state_expired_without_confirmation_path"
                        )
                        self._diag_count(lane, "gate_rejections", expiry_reason)
            if expired:
                self._diag_count(lane, f'{expired["side"]}_expired')
                self._diag_count(lane, "gate_rejections", f'{expired["side"]}_order_expired_by_timer')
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
                self._diag_count(lane, "exit_signals_emitted")
                self._diag_count(lane, "orders_submitted")
                submitted.append(asdict(intent))
            else:
                self._diag_count(lane, "orders_rejected")
                self._diag_count(lane, "gate_rejections", "timer_exit_coordinator_rejected")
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
                "adapters": {k: self._adapter_snapshot(self.adapters[k]) for k in self.REQUIRED_LANES},
                "diagnostics": self.diagnostics}

    @classmethod
    def from_snapshot(cls, state, adapters: dict[str, Adapter],
                      entry_window_seconds: float | None = None):
        expected_v1 = {"schema_version", "sequence", "last_slot", "last_received_ms", "coordinator"}
        expected_v2 = expected_v1 | {"poisoned", "poison_reason"}
        expected_v3 = expected_v2 | {"adapters"}
        expected_v4 = expected_v3 | {"entry_window_seconds"}
        expected_v5 = expected_v4 | {"diagnostics"}
        if not isinstance(state, dict) or state.get("schema_version") not in (1, 2, 3, 4, cls.SCHEMA_VERSION):
            raise ValueError("invalid observer snapshot")
        version = state["schema_version"]
        expected = (
            expected_v1 if version == 1 else
            expected_v2 if version == 2 else
            expected_v3 if version == 3 else
            expected_v4 if version == 4 else expected_v5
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
        if version >= 5:
            saved = state["diagnostics"]
            if not isinstance(saved, dict) or set(saved) != set(cls.REQUIRED_LANES):
                raise ValueError("invalid observer diagnostics checkpoint")
            if any(not isinstance(saved[lane], dict) for lane in cls.REQUIRED_LANES):
                raise ValueError("invalid lane diagnostics checkpoint")
            obj.diagnostics = saved
        return obj
