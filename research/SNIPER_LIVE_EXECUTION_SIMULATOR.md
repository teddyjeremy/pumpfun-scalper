# Forward live-event paper execution simulator

This module is a paper-only reference execution model, not a profitable strategy or live trading system.

## Safety and limitations
- No transaction builder, signer, private key, wallet access, or RPC submission.
- Signals must be independently produced by strategy adapters and frozen before observation.
- Fills are virtual reserve-derived references at later eligible events; they are not guaranteed inclusion or executable prices.
- Delay and order expiration are explicit.
- Fees are modeled as event fee basis points; input-side buy fee and quote-side sell fee are approximations.
- Gas is configurable and applied once per side.
- Reserve math uses a constant-product approximation, not validated Pump protocol exact quote math.
- No priority queue, mempool/Jito competition, validator ordering, race, rejection, partial fill, RPC simulation, retries, or feed adapter yet.
- No performance claims from this module alone.

## Schema
Intent: lane, mint, side (buy/sell), created_ms, delay_ms, amount_quote, expiry.
Event: mint, quote_reserves/virtual_sol_reserves, token_reserves/virtual_token_reserves, fee_bps, creator_fee_bps.

## Source-code audit of the shortlisted lane definitions

The current `pumpbot/sniper.py` contains related pre-existing research lanes. They are not automatically identical to the shortlist as defined in prior research summaries, and their marks are not the newer event-driven executable replay:

| Shortlist | Source | Rule mechanism and audit caveat |
|---|---|---|
| A: multi-buyer one-position | `_cluster_portfolio_process` | Signal buy and other non-creator buyers collected within signal signature; later transaction accepted if >=2 buyers, no shared position. |
| B: multi-buyer cluster | `_cluster_process` | Similar same-signature buyer cluster, but independent per-mint positions (not a single shared portfolio); results/overlap need normalization. |
| C: historical V2 benchmark | `HighConvictionConfirmationLane` in `confirmation_lane.py` | Signal -> confirmation with buyer count/buy volume/positive flow/no creator sell/momentum -> separate execution sequence; current configuration and historical V2 run settings must be verified before replaying. |
| D: wallet-loss guard overlay | `ClusterPortfolioWalletGuard` | Guard is applied to a one-position multi-buyer portfolio, locks a signal wallet after a losing trade. The original historical guard analysis was retrospective; forward validity remains unproven. |

The shortlist must be reproduced from frozen source settings and evaluated as independent, non-overlapping virtual wallets. No mixing with the K/B scalper lanes.

## Existing source execution assumptions (not production execution)
The legacy sniper lanes use event timestamps, spot reserve-derived prices, a configured slippage factor, fee multiplier and gas deduction. They trigger exits on the observed event mark and may use timer exits with stale marks. They do not represent a transaction queue, submission, acknowledgment, confirmation, retry, partial fill, or later executable slot fill. Avoid calling these "live execution simulations."

The new execution layer must not quietly use those legacy exit/fill assumptions while claiming to model realistic order execution. Strategy signals and execution policy need separate adapters.

## Next build requirements
1. Freeze/record each lane's parameter values and source revision at observation start.
2. Feed only causal transaction/event inputs; capture source signature, slot, event ordering, receive timestamp and observation timestamp.
3. Separate signal generation from virtual order submission and fills; retain each lane's isolated virtual wallet and ledger.
4. Model entry/exit pending states, deadline, later-event eligibility, failures, retries (bounded), fees, priority costs and conservative fill-selection rules.
5. Exit management must mark trigger separately from actual simulated exit fill and include stale-price handling.
6. Add feed integrity/coverage and duplicate/out-of-order event auditing.
7. Publish artifacts (signal, order, fill, ledger, session report); validation-only workflow runs must not be described as market observations.

## Tests
Tests cover delay eligibility, mint matching, lifecycle, accounting output, fee boundary and expiry. CI verification is still required before this module is trusted.


## Event integrity audit (integrated into Sniper callback; coverage limitations remain)

`pumpbot/sniper_event_audit.py` audits decoded event envelopes as `Sniper.on_events` receives them, before strategy logic consumes them. JSONL audit records retain signature, slot, receive timestamp, event index, event type and mint, with separate issue records for duplicates, missing metadata and slot/receive regressions. The audit does not reorder events. Both duplicate cache and in-memory retained records are bounded; the journal is the persistent record. This is downstream of websocket signature deduplication and decoded log events: it cannot detect transactions the provider never delivered, missed events suppressed by upstream dedupe, or websocket downtime completeness. It does not establish authoritative chain completeness.


## Feed telemetry foundation (added; not yet observation-ready)

`pumpbot/feed.py` now reports endpoint connect/disconnect, reconnect gaps, duplicate signatures, signatures without decoded events, notification counts, per-endpoint message counts, decoded event counts and last-message timestamps through a callback. Sniper journals these records. This is operational telemetry, not completeness verification: websocket `logsSubscribe` still lacks historical catch-up, provider completeness guarantees, transaction-level CPI recovery for this intake path, and slot continuity reconciliation. Processed-commitment logs and upstream signature deduplication can suppress/omit data. Four paper portfolios remain unwired; no observation session should be interpreted as started.


## Cross-provider feed coverage tracker

A bounded tracker records signature observations by provider, per-provider slot ranges, repeated delivery and cross-provider matches. It explicitly labels slot ranges as observed bounds rather than proof of complete coverage. It cannot discover unseen transactions, prove continuity, or recover transactions. It is an intake audit adjunct, not a strategy input or execution feed.

A reconnect fix also ensures that clean websocket closure is treated as interruption, with retry backoff rather than immediately reconnecting in a tight loop.
