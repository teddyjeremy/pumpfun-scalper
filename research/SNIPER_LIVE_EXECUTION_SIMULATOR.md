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


## Repository integration audit — 2026-11-29

This section supersedes older status statements above where they conflict with the source/workflow audit below. It records what is present versus what is actually connected. A passing unit-test workflow is not a market observation.

### Existing components and verified boundaries

| Component | Existing implementation | Verified connection / limitation |
|---|---|---|
| Helius K/B observation | `.github/workflows/helius-paper-observation.yml` | Runs `python -m pumpbot.bot` with `LANES=K,B`, performs pytest first, then reports and uploads data. It is the legacy K/B observer, not the Sniper four-lane execution observer. |
| Sniper forward workflow | `.github/workflows/sniper-forward-paper-observation.yml` | Currently checks the Helius key, installs dependencies and runs pytest. Its own safety attestation explicitly says feed-to-four-lane wiring is not connected and the run is NOT a market observation. |
| WebSocket feed | `pumpbot/feed.py` | Connects to configured endpoints, subscribes to Pump program logs, deduplicates signatures, decodes logs and calls `on_events(evs, sig, slot, recv)`. It emits connection, disconnection, reconnect-gap, duplicate-signature, decoded-event and no-decoded-event telemetry. It has no historical catch-up or authoritative completeness reconciliation. |
| Sniper event audit | `pumpbot/sniper_event_audit.py` | Audits event envelopes after decoding and as the Sniper callback receives them. It does not restore missing provider events, reorder the stream, or distinguish a conflicting duplicate payload from an exact duplicate by content hash. |
| Generic virtual execution primitives | `pumpbot/live_exec_sim.py` | Provides `Intent`, `Fill`, `VirtualWallet` and append-only JSONL writing. It is not evidence that strategy signals from Sniper are submitted to these wallets. |
| Chronological curve replay | `pumpbot/sniper_event_sim.py` | Replays archived transaction/tape datasets using exact integer curve quote helpers and validates observed transitions. This is an offline dataset simulator, not the live-feed adapter for the forward workflow. |
| Shortlisted strategy lanes | `pumpbot/sniper.py`, `confirmation_lane.py` | Related historical lane logic exists, but the readiness audit does not establish four independent forward signal adapters wired into the event-driven simulator. Freeze exact settings and source revisions before any comparative observation. |
| CPI recovery | Existing recovery work from PR #69 | Restores missing CPI events in the historical archive/reconstruction workflow. The current WebSocket forward intake path is not shown invoking that recovery path transaction-by-transaction. |

### Concrete integration conclusion

The repository contains reusable building blocks, but the forward Sniper observation is not yet end-to-end connected. In particular, the two workflows must not be conflated:

- The Helius workflow is an operational K/B paper-observation workflow with reporting and artifact upload.
- The Sniper forward workflow is currently a dependency/test/safety-validation workflow only.
- The feed callback, Sniper event audit, historical lane logic, generic `VirtualWallet` primitives and offline curve replay are separate capabilities. Their presence in the same repository does not prove a connected signal-to-order-to-fill-to-ledger path.

### Remaining integration gaps (deduplicated)

1. **Live event intake contract:** define and test one canonical event envelope carrying mint, signature, slot, transaction/event index, event type, receive time and source provenance from Feed through Sniper.
2. **Recovery and completeness:** connect the CPI/transaction recovery mechanism to forward intake where supported; reconcile slot/signature coverage after disconnects. Telemetry alone is not catch-up.
3. **Integrity semantics:** distinguish exact duplicate events from conflicting payloads sharing a signature/index; validate field types and required metadata; persist counters without relying only on bounded in-memory records.
4. **Strategy adapters:** freeze the four shortlisted lane definitions and settings; prove each consumes the same causal event stream while maintaining independent state and virtual capital. Do not reuse K/B lanes as a substitute.
5. **Execution adapter:** explicitly connect each frozen signal to a lane-specific virtual wallet/order lifecycle. Keep trigger time distinct from eligible fill time; model expiry, rejected/unfilled orders, entry/exit fees, gas, and open positions.
6. **State persistence:** prove wallet, pending-order, position and ledger state can be restored after process restart without duplicate fills or lost positions.
7. **Session lifecycle and artifacts:** graceful shutdown must finalize all lanes and publish feed telemetry, integrity audit, signals, orders, fills, per-lane ledgers, unresolved pending/open positions, and a session completeness report.
8. **Workflow gate:** the Sniper workflow must remain clearly labelled validation-only until the preceding path is implemented and independently tested. Only then can a separately labelled forward paper-observation run be considered.

### No-repeat implementation policy

Before adding code, check the existing implementations and tests named in this document. Extend them rather than creating parallel feed, event-audit, wallet, replay, or reporting systems. Do not rerun historical strategy sweeps already documented in the research history; the next validation target is integration correctness and artifact completeness, not another parameter search.

### Acceptance criteria for a one-hour Sniper paper observation

- The workflow executes the Sniper feed-to-strategy-to-virtual-execution path, not just pytest.
- Four isolated paper lanes have frozen configuration and independent wallet/ledger state.
- Every decision and virtual order can be traced to source signature, slot, event index and timestamps.
- Entry and exit fills occur only on eligible later events under documented delay/expiry rules.
- Feed gaps, reconnects, duplicate/conflicting events, recovery provenance and missing coverage are reported.
- Restart and graceful-shutdown tests preserve pending orders, open positions and final balances.
- The final artifact contains a complete session summary and explicitly lists unresolved/incomplete records.
- No private key, signer, transaction submission, or real-money execution is introduced.


## Feed-to-canonical-event integration update — 2026-11-29

Implemented and merged via PR #82 (merge commit `67ca7c342ac1f5b76ac7228a95bcb2bc5a0511b3`). The full Python test workflow and compile step passed on the merge commit. This feed/event-handling increment is merged; the overall forward observer is not yet observation-ready.

- `Feed` now fingerprints each successful notification's log payload by SHA-256 while deduplicating signatures across configured endpoints.
- Exact repeated signature/payload pairs are counted as duplicate notifications.
- A repeated signature with a different log payload is counted separately as a conflicting duplicate and quarantined: the second payload is not forwarded to strategy callbacks.
- Feed snapshots expose the conflicting-signature counter.
- The Sniper feed opts into source metadata without changing the default four-argument callback used by the legacy observer. The Sniper callback receives the redacted endpoint label as an optional fifth argument.
- Sniper journals a `sniper_canonical_events` JSONL stream. Each decoded event record contains signature, slot, per-transaction decoded-event index, event type, mint, receive timestamp, redacted source endpoint, SHA-256 payload digest, and decoded payload.
- The existing event-integrity audit now stores payload digests and source endpoint, distinguishes conflicting duplicates from exact duplicates, and validates integer metadata without accepting booleans as integers. Event types are restricted to create/trade/complete.
- Added focused tests for feed-level exact/conflicting signature payloads and event-level conflicting duplicate payloads/schema types.

### Boundary that remains explicit

This establishes a canonical, source-aware record for events actually delivered by `logsSubscribe`; it does not establish complete chain coverage. It does not add reconnect catch-up, confirmed-block reconciliation, or live CPI recovery. The feed still uses provider log notifications as its intake source, and the existing archive CPI recovery path is not automatically invoked here. Event index is the decoded order within the received transaction log payload, not Solana's canonical transaction index within a slot. The event stream preserves callback arrival order and flags regressions; it does not reorder events.

### Verification status

- Source changes and targeted regression tests have been committed to the feature branch.
- Full pytest and CI results must pass before merge.
- After tests pass, inspect the generated `sniper_canonical_events`, `sniper_event_audit`, and `sniper_feed_telemetry` journals on a controlled fixture before treating this integration as validated.


## Forward CPI recovery integration — in progress

- Fixed the confirmed-block reconstruction decoder so transactions with absent or truncated `meta.logMessages` are still passed to the existing `events_from_transaction()` decoder. This preserves the existing CPI-first / log-fallback behavior from the merged CPI recovery work.
- Added a regression test proving a CPI-only transaction is decoded by the confirmed-block row builder even when logs are absent.
- This is the first integration fix only. The forward WebSocket callback still processes processed events immediately; confirmed-block recovery is not yet wired into the Sniper dispatcher.
- Remaining: introduce a non-blocking slot confirmation/recovery coordinator that buffers processed notifications, fetches confirmed blocks, dispatches canonical transaction/event order once, preserves event source and observation timestamps, and quarantines unresolved slots/fetch failures. Do not feed the same signature to strategy lanes twice.
- Acceptance requires tests for multi-transaction slot ordering, multiple events per transaction, exact duplicate suppression, conflicting payload quarantine, CPI-only and log-only recovery, failed/never-confirmed slots, and bounded buffer/shutdown behavior. Until those pass, forward recovery and one-hour paper observation remain NOT READY.


## Confirmed-slot forward dispatcher integration — implementation added, validation pending

The forward path now has a bounded asynchronous coordinator in `pumpbot/forward_recovery.py`:

- Processed WebSocket notifications are wake-up hints only. Sniper no longer dispatches their decoded log events directly into strategy lanes.
- The feed callback enqueues the notification's slot without awaiting RPC work. It also enqueues notifications whose logs decode to zero events, so a CPI-only transaction can still trigger confirmed-block recovery.
- A worker fetches each queued slot using the existing `slot_order.fetch_confirmed_block` implementation via `asyncio.to_thread`, keeping blocking RPC calls off the feed event loop.
- The worker decodes every confirmed transaction with the existing `events_from_transaction()` CPI-first/log-fallback decoder. It dispatches create, trade and completion events in the block's transaction order and each transaction's decoded event order. It does not use the historical trade-only `rows_from_block()` projection as the live event source.
- Original processed receive time and source endpoint are retained when the transaction was observed. Transactions recovered without a matching processed notification are labelled `confirmed_block_recovery` and use recovery time. Canonical journal rows include confirmed-block provenance and transaction index.
- Duplicate slot notifications are coalesced; processed-slot retention and signature observations are bounded. Queue overflow, missing slot/signature, RPC failure, dispatch failure and shutdown leftovers emit telemetry.
- A failed dispatch quarantines the slot and is not replayed, avoiding duplicate side effects after a partially dispatched slot. An interrupted in-flight slot is listed as unresolved at shutdown.
- The coordinator uses the configured Helius API key and confirmed `getBlock`; it does not sign or submit transactions.

### Important remaining limitations before observation

- This integration is not yet proven by CI on the current head. New tests cover canonical block order, CPI-only decoder handoff, failed fetch isolation, bounded queue overflow and feed wake-up when logs contain no decodable event.
- Slot order is canonical within each confirmed block. Across slots, dispatch order follows slot notifications entering the queue; late/out-of-order slots are still detectable by the existing event audit but are not yet reconciled against a confirmed-slot watermark.
- Queue overflow and RPC failure are explicitly reported, but automated requeue/backfill of those missed slots is not implemented. A failed slot remains a coverage gap, not a successful recovery.
- Graceful shutdown reports queued and interrupted in-flight slots; it does not wait indefinitely for outstanding RPC requests.
- Strategy dispatch uses the same existing `Sniper.on_events` path. This does not yet prove the four shortlisted strategies are wired into the separate generic virtual execution wallets/order lifecycle described above.
- Updated `.github/workflows/sniper-forward-paper-observation.yml` to run `python -m pumpbot.sniper` in `MODE=paper` for the selected 30/60-minute discovery window plus the configured 10-minute tail, then upload its journals. This workflow change is not yet validated by a successful CI run or a controlled market observation; the one-hour paper run remains NOT READY.


## Forward confirmed-slot recovery status — 2026-11-29 (PR #83 merged)

PR #83 merged as `8afd72f7f75d3bdfcf737e85e4f39b5c2a802539`. The CPI-only decoder handoff and bounded confirmed-slot coordinator are now on main. The PR Python and replay checks passed, and the multi-pass executable simulation workflow completed successfully before merge.

Verified implementation: processed feed notifications wake recovery; confirmed blocks are fetched off-loop; the existing CPI-first decoder dispatches successful transactions in block order; feed observation metadata is attached where retained; failed chain transactions are skipped; fetch/dispatch failures and overflow are reported. No signing or transaction submission was introduced.

**Remaining blockers, not solved by PR #83:**
- No confirmed-slot watermark or robust cross-slot reorder/continuity reconciliation. Queue processing order can reflect notification arrival, not a guaranteed complete chronological stream.
- Queue overflow and RPC failures are reported but do not automatically retry/backfill missed slots; a coverage gap remains.
- Recovery observation retention is bounded and no restart persistence of coordinator state is established.
- This forward Sniper event path does not yet establish the four shortlisted strategy adapters connected to independent generic virtual wallets, order/fill lifecycle and durable ledger state.
- The manual paper-observation workflow invokes `python -m pumpbot.sniper`; it is not yet proof of the four-strategy executable-value simulator acceptance criteria above.

Therefore **confirmed-slot recovery is merged; one-hour four-lane paper observation remains NOT READY**. Next work is gap-safe stream ordering/backfill and end-to-end signal-to-virtual-order wiring plus durable state/artifacts. Do not repeat strategy sweeps.


## Wallet snapshot persistence merged — PR #91 (2026-11-29)

PR #91 was merged to main as `d22cba0bc9c9808630d42feb95f4ddf17ffafc98` after Python tests and research replay tests passed. It adds local virtual-wallet snapshot persistence, atomic JSON replacement and validation of restored financial/position/pending/history state. This is a component-level improvement only: the four Sniper shortlist lanes are not yet wired to these wallet snapshots and restart acceptance for the full event-to-fill pipeline is not established.

## PR #87 continuity branch audit against updated main

PR #87 (`feat/confirmed-slot-continuity-recovery`) is 22 commits ahead of its merge base and one commit behind updated main (PR #91). It is not yet integrated or verified against the updated main. The branch's recovery ledger and watermark implementation is still preliminary. Dispatch callback failure can occur after partial downstream application; signature persistence only follows successful callback completion, so a restart/retry can duplicate partial downstream effects. A failed slot blocks watermark advancement but does not itself establish atomic lane-side effects or an automatic durable repair process. Quarantine, signatures and slot completion need consistent recovery semantics, bounded retention/reconciliation, and end-to-end idempotent dispatch acceptance before merging. Treat PR #87 as validation-pending; do not merge it or claim continuity guarantees based on component tests alone.

## Current gate

**One-hour four-lane paper observation remains NOT READY.** The next work must establish event-level stable idempotency, crash-safe lane application or an equivalent replay-safe protocol, restart-safe gap repair and confirmed coverage, integration of the four shortlisted strategy adapters with four independent persisted virtual wallets, and acceptance tests for duplicate/conflict/partial dispatch, ordering, gaps, restart, overflow, RPC failures, and fill accounting. The observation must remain paper-only.


## Durable dispatch ledger primitive — PR #92 (2026-11-29)

A draft PR (#92) introduces a durable signature/payload transaction dispatch ledger: claims are persisted before downstream work, completion is persisted after, conflicts are recorded, and capacity exhaustion is fail-closed. The tests cover persistence/restart, duplicate claim state, conflict, capacity, and malformed snapshots. Both GitHub Actions `test` checks completed successfully for PR #92 commit `628b1ad58f6f9541b17bbd68fb514d2ecb31e921`. This is intentionally **not integrated into Sniper dispatch**: a persisted claim with no completion is ambiguous after a crash and must be quarantined pending reconciliation, not blindly retried. The primitive does not provide atomic multi-lane side effects, durable slot-gap coverage, or full observation readiness.


### PR #92 merge and follow-on continuity audit — 2026-11-29

PR #92 was merged after the corrected restart-quarantine expectation passed Python tests and research replay CI. Merge commit: `a59f250150ab8e900082db920eb4fa6152cbeee1`. The dispatch ledger remains a standalone component; merging it is not evidence of lane-level dispatch integration or paper-observation readiness.

PR #87 (`6ddc62baea6d633f7bf408968088486ba10f4a4f`) still passes its prior Python, research replay, and event-driven simulation checks, but its branch base predates main's recent changes and requires reconciliation. Audit of its forward recovery implementation confirms unresolved safety limitations: callback side effects and persisted signature claims are not transactional; if dispatch partially applies then raises, slot-level quarantine may not identify which downstream lane applied the event; range and watermark snapshots are separate writes; and produced-slot range enumeration alone does not establish independent RPC completeness. Therefore PR #87 is not safe to merge as-is. Require targeted fixes and acceptance tests on a branch rebased against current main.

**Status remains NOT READY for one-hour paper observation.** Next integration must explicitly make event application idempotent across each lane's restart boundary, persist lane state and event application/reconciliation consistently, and test partial failures before advancing slot coverage.


## Forward dispatch ledger integration increment — 2026-11-29

- Connected the existing durable signature dispatch ledger to the confirmed-slot worker. The worker persists a claim before callback application and completion after callback returns.
- Sniper supplies a persistent ledger path in its data directory. Completed signatures are skipped on later encounters; conflicting, quarantined, ambiguous restart claims and capacity-exhausted ledger states fail closed and quarantine the current slot rather than dispatching those events.
- The worker tracks signatures claimed in the current process to prevent a duplicate callback attempt after an in-process callback failure.
- Added regression coverage for repeated signature dispatch across slots and ambiguous claims recovered from a prior process.
- Important: this remains a fail-closed at-most-once attempt boundary, not an atomic lane transaction. A callback that partially mutates lanes before failing remains ambiguous and is quarantined; lane-level rollback/reconciliation is not provided. A completed ledger record only confirms callback return, not atomic wallet state persistence. The corrected PR #94 Python and Research replay CI workflows both passed on the final head; PR #94 was merged to main. This validates the covered test paths only, not runtime observation or atomic lane persistence.


### CI correction follow-up — 2026-11-29

- The first PR #94 CI run exposed a regression-fixture issue: the restart-quarantine test's transaction fixture did not decode to an event, so it never exercised the ledger. The test now supplies a deterministic decoded event matching the pre-existing claim.
- Hardened the coordinator: a repeated signature already claimed during this process now quarantines the slot instead of silently continuing and counting the slot as recovered.
- CI rerun is pending. Do not consider PR #94 verified or merge until both Python and replay workflows pass.


## Dispatch ledger integration validation and merged status — 2026-11-29

- PR #94 merged to main (squash merge commit `e167851c97b90d8a86a5677305fec623e879d07e`).
- Corrected head CI verified: Python tests workflow passed; Research replay tests workflow passed.
- Scope: canonical confirmed-block dispatch uses durable claim/completion ledger and quarantines ambiguous or repeated in-session claim states. The regression fixture was corrected and same-session duplicate-slot handling hardened.
- These checks do not establish atomic state application across strategy lanes or fully persistent slot coverage/reconciliation. Paper observation remains NOT READY pending slot continuity, lane restart persistence/reconciliation, overflow and partial-failure acceptance tests, and runtime feed quality validation.


## Produced-slot range discovery increment (2026-11-29)

Added a bounded `getBlocks` confirmed-commitment helper that validates inclusive bounds, API result shape, integer slot values, duplicate entries and ordering. Focused tests exercise unordered results, duplicate rejection and invalid bounds. This is a prerequisite for gap reconciliation, not a continuity guarantee: the forward coordinator does not yet invoke range discovery automatically, persist a coverage watermark, or safely reconcile partial lane application. Paper observation remains NOT READY.


## Crash-safe coverage journal increment (2026-11-30)

- Added a schema-validated durable slot-coverage journal using atomic temp-file replacement and fsync, with monotonic contiguous watermark recomputation and explicit unresolved/quarantined states.
- Journal rejects invalid entries, corruption, downgrade of completed slots, and implicit promotion of quarantined slots. Missing slots block watermark advancement.
- Focused tests cover persistence/reload, contiguous boundaries, unresolved/quarantine blocking, gaps, and corrupt-state fail-closed behavior.
- This journal is a standalone primitive at this stage and is **not yet wired into ForwardSlotRecovery**. It is not proof of chain completeness, and a baseline boundary must be established by the reconciliation coordinator. Lane callback application is not atomic. Observation remains NOT READY.



## Integrated forward slot coverage (2026-11-30)

- The forward coordinator now records confirmed slots to the durable coverage journal when enabled; Sniper supplies a persistent coverage file beside the dispatch ledger.
- Successful callback completion records coverage; block-fetch failure records unresolved; callback/ledger ambiguity records quarantine and prevents watermark advancement.
- Queue-overflow slots are durably marked unresolved and deferred for bounded chronological requeue. Persisted unresolved slots are queued for recovery on restart; quarantined slots are intentionally not auto-replayed.
- This is still notification-driven recovery, not exhaustive chain reconciliation: it does not automatically enumerate all missing slots from a gap or prove provider completeness. Callback application and lane persistence are not atomic. Quarantines require manual resolution and observation remains NOT READY.



## Automatic notification-gap range discovery — integration candidate

The forward coordinator now detects a forward jump between notification slot numbers
and launches bounded confirmed-slot enumeration for the intervening range. The
range helper returns produced slots only; gaps in slot numbering are not treated
as transactions. Enumeration errors are reported for supervised retry and do not
invent produced slots. A focused test covers range discovery.

**Not a completeness or ordering guarantee:** discovered slots are queued after
the notification that triggered discovery may already be queued. Chronological
dispatch across the live queue and discovered backfill is therefore not yet
guaranteed. Coverage cannot be declared authoritative based on this mechanism.
A provider's getBlocks response is not independently validated against a second
source. Partial callback effects remain ambiguous and quarantined. Paper observation
remains NOT READY until ordered intake/reconciliation and crash-safe downstream
application are acceptance-tested.


### Discovery-task shutdown behavior update

Shutdown now awaits outstanding automatic bounded range-discovery tasks before producing the recovery status report. This prevents the report from racing a still-running discovery request and ensures discovery failure telemetry has been emitted before the coordinator reports. This is not worker-queue draining: queued slots and unresolved recovery remain visible, and no completeness claim is made. Failure of a discovery RPC is telemetry-supervised and still requires a later reconciliation attempt.


### Canonical envelope validation hardening

The Sniper integrity audit flags wrong-type mint, payload-digest, and endpoint provenance fields. This diagnostic guard does not sanitize or transform payloads and does not make downstream strategy callbacks atomic. Validation errors remain recorded as integrity issues; observation readiness is unchanged.


## Batched recovery safety increment — chronological barrier primitive

A standalone bounded slot-order barrier was added for integration and acceptance
work. It validates slot/range inputs, blocks release while earlier reconciliation
ranges remain unresolved, rejects capacity overflow, and fails closed on range
errors until explicit reconciliation resolves that barrier. Its focused tests
exercise release ordering, failed-range blocking and validation.

This primitive is not yet wired into the live worker's queue, and does not
establish a verified coverage baseline, transactional strategy-lane persistence,
independent provider verification, or an observation-ready state. The existing
worker can still dispatch slots according to queue-arrival timing. The
one-hour paper observation remains NOT READY until full worker integration and
end-to-end acceptance tests pass.


## Chronological gap-dispatch gate

Forward recovery now waits for notification-triggered bounded gap discovery before processing the triggering higher slot. If discovery queues earlier produced slots, the higher slot is deferred behind them. If range discovery fails, the range remains a fail-closed barrier and affected later slots are deferred rather than dispatched. This gate is process-local: it does not independently prove chain coverage, survive process restart as a barrier state, or make multi-lane callback application transactional. Manual/supervised reconciliation is required to clear failed ranges.


## Persistent failed-discovery barriers

When a coverage journal path is configured, failed automatic slot-range discovery barriers are persisted in that journal and restored at coordinator startup. Successful reconciliation of the exact failed range clears its barrier. The journal remains a research recovery record: it is not an independent provider proof, does not imply every integer slot in a range was produced, and cannot make strategy callbacks transactional. Without a configured coverage journal, barrier persistence is not enabled. Restart acceptance must verify later-slot blocking and supervised reconciliation.



## Supervised paper-observation acceptance gates

The following acceptance checks are added to the reliability gate before paper-observation results are treated as trustworthy:

- A failed automatic gap-discovery range is journaled with the coverage store and restored fail-closed after coordinator restart.
- Later slots blocked by a failed range are recorded unresolved and remain deferred until range reconciliation succeeds.
- Ambiguous callback failures quarantine the slot; a dispatch-ledger claim left incomplete is quarantined when the ledger is reopened, not replayed automatically.
- Acceptance CI must exercise these behaviors along with chronological recovery and replay tests.

These checks are conservative by design. They do not make strategy callbacks atomic or guarantee provider completeness. Quarantined state requires explicit operator investigation/resolution. Do not use the paper simulator as evidence of live execution reliability or authorize live signing/submission. Begin supervised paper observation only after CI passes and an operator reviews unresolved/quarantined counts, lane accounting, persistence paths, and provider health.


## Four-lane paper observer bridge contract (integration candidate)

Added `pumpbot/four_lane_paper_observer.py` as a causal orchestration boundary
for exactly four adapter IDs (A-D) and four isolated virtual wallets.

- The bridge consumes a canonical transaction summary and decoded reserve events.
- Existing pending paper orders are processed against the event first; strategy
  callbacks are evaluated only afterward. Emitted intents require a minimum
  delay, preventing signal-event fills.
- Lane IDs must match. Adapter failures are surfaced as fatal for the call;
  out-of-order slots/receive times are rejected.
- Observer checkpoints include the coordinator's wallet snapshots, signature
  cache and sequence/ordering markers.
- Focused contract tests exercise lane isolation, restart checkpointing,
  chronology, delay enforcement and adapter failure handling.

**Not strategy integration or observation readiness:** adapters are injected
callbacks and are not the frozen research strategies yet. The observer is not
connected to the Sniper confirmed-slot recovery worker, does not serialize
adapter-specific internal state, and does not provide atomic checkpointing
between adapter state and virtual-wallet state. The accounting engine remains
reserve-derived reference fills. Paper observation remains NOT READY until the
four actual adapters are pinned, wired to ordered confirmed dispatch and
transactionally/reconciliably persisted with comprehensive acceptance testing.


## Consolidated forward-observation readiness status (2026-11-30)

The forward observation workflow is deliberately validation-only until the shortlisted four adapters (A-D) are connected to the canonical confirmed-block dispatch and virtual execution layer. A workflow passing compile and tests is not a live feed observation, paper trading session, or strategy performance measurement.

### Verified remaining integration blockers

- The canonical confirmed-slot recovery worker and bounded gap-discovery scaffolding exist. Notification gaps are discovery hints; provider completeness and strict durable end-to-end slot coverage are not certified.
- FourLanePaperObserver is a generic causal adapter bridge, but the shortlisted Sniper strategy definitions are not yet implemented as its four adapter callbacks.
- The existing Sniper strategy lanes have their own legacy entry/exit accounting. Simply wrapping those outputs as intents would risk duplicated accounting and incompatible execution assumptions.
- Recovery dispatch, lane snapshots and execution ledger need one reconciled, crash-safe transaction boundary. A callback failure after partial lane mutation cannot safely be blindly retried.
- No observation is ready to be represented as a comparative four-lane execution session until the above wiring and restart/coverage acceptance tests pass.

### Stop-gap workflow

The GitHub Actions forward workflow now performs package compilation and the full pytest suite only. It no longer starts a websocket feed or labels a run as a paper observation. This is an intentionally fail-closed operational change, not a claim that the integration work is complete. No signing or transaction submission is introduced.
