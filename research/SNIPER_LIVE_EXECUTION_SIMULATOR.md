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


## Confirmed-slot range discovery groundwork — continuity work in progress

Added `fetch_confirmed_slots(start_slot, end_slot, api_key)` to the existing `pumpbot/slot_order.py` module using Solana confirmed `getBlocks`. This enumerates produced slots within a bounded caller-specified range and excludes skipped slots; a focused mocked RPC test was added. This is groundwork only: it is not yet wired to ForwardSlotRecovery's watermark, gap detection, ordered backfill queue, or persistent recovery cursor. Coverage repair and one-hour observation remain NOT READY until that integration and failure handling are implemented and tested.


## Watermark and range reconciliation increment — partial, validation not complete (2026-11-29)

The continuity feature branch now contains an initial `ForwardSlotRecovery.reconcile_range(end_slot)` implementation using the confirmed produced-slot range helper and existing confirmed-block fetch retry path. It sequentially fetches and dispatches recovered produced slots, retains an explicit watermark, and can atomically persist the watermark to a configured JSON path. Tests were added for ordered range dispatch/watermark advancement and failure preserving the cursor.

This is **not yet safe for deployment or merge**. The reconciliation method is not unified with the live notification queue worker: both paths can independently dispatch events. The range retry path does not yet implement durable transaction/event idempotency across partial dispatch, persisted quarantine of failed ranges, automatic overflow-triggered repair, or complete restart recovery. A watermark alone is insufficient to guarantee exactly-once processing. CI and test execution on the current feature head have not been verified.

Next acceptance increment remains: unify notification handling and reconciliation behind one ordered coordinator; durably record unresolved/quarantined coverage; make transaction dispatch retry-safe; automatically repair overflow and missed ranges; add restart, ordering, duplicate and partial-dispatch regression tests; verify CI before merge. Do not start the one-hour observation until these gates and the separate four-lane execution/persistence gates above pass.


## Persistent signature ledger and quarantine increment — validation pending (2026-11-29)

The continuity feature branch now persists a recovery ledger (when configured) containing dispatched transaction signatures and quarantined slots. Confirmed-slot dispatch and range reconciliation consult the signature ledger to avoid redispatching already successfully delivered transaction signatures across coordinator restarts. Queue overflow and terminal confirmed-block fetch failure now mark slots quarantined and persist ledger state. A focused restart/idempotency test was added.

This does **not** establish exactly-once delivery: a process crash between callback side effects and ledger persistence remains a possible duplicate window, and a signature ledger cannot roll back partially applied downstream strategy state. Automatic range repair is not yet triggered by quarantine/overflow. The live queue path still processes notification-triggered slots separately from watermark reconciliation; ordering coordination remains incomplete. Latest head has not been run through verified CI/tests.


### CI syntax-fix incident — 2026-11-29

Two consecutive CI attempts failed during test collection because literal escaped newline sequences were inadvertently committed in `pumpbot/forward_recovery.py`. The initial syntax defect in the recovery-ledger method was corrected, but the subsequent CI logs identified two remaining escaped-newline sequences in the terminal quarantine assignment and shutdown summary dictionary. Both have now been replaced with real line breaks in commit `b2a28643b0fc66cb117149b2290e29f351e06a9`. The event-driven simulation workflow succeeded on the prior commit, while Python tests and replay tests failed during collection. New CI results for the corrected head have not yet been confirmed. Do not consider the fix validated until the workflows rerun and pass.


### Post-fix source audit — ledger integration defect identified (2026-11-29)

Inspection of the current `pumpbot/forward_recovery.py` head shows that the persistent `dispatched_signatures` set is loaded and serialized, but the shown notification worker and `reconcile_range()` do not consistently consult it or populate it after successful dispatch. The restart/idempotency test therefore does not establish signature-ledger protection in the production paths. In addition, the range reconciler bypasses the notification worker's dispatch-failure quarantine/statistics path, and the range reconciliation cursor advances to `end_slot` after iterating the helper's produced-slot list without a durable per-slot coverage record. The worker and range path remain separate and can race or duplicate downstream dispatch.

This is a source-level finding, not a CI failure. The latest head still has no verified new CI run available from the GitHub workflow-run lookup. The current status remains **NOT READY**. Required correction is a single authoritative serialized slot processor, with durable success/failure records and recovery replay semantics; do not rely on the existing signature ledger as an idempotency guarantee until its actual use is tested in both paths.


### Reconciliation ledger follow-up — 2026-11-29 (validation pending)

On PR #87 head `ad825fc9bffc1d4bbd73f39b930c16c7f107e522`, range reconciliation now checks persisted transaction signatures before dispatch and saves signatures after successful callbacks, records completed slots, and clears unresolved status for successfully reconciled slots. The coordinator initialization defect that discarded loaded unresolved-slot state by reinitializing the set was also corrected.

The three workflows on the prior head `9172fc2ae7fef69c911e5707512fe024f0930c80` passed (Python tests, replay tests, and event-driven executable simulation). These results do **not** validate the new follow-up commit `ad825fc9bffc1d4bbd73f39b930c16c7f107e522`; new CI is pending/unavailable at this update.

Remaining blockers: queue worker and range reconciliation still are not one serialized processor; range reconciliation does not yet persist/verify per-slot coverage before advancing the watermark; dispatch callback side effects can still occur before ledger persistence; unresolved slots/overflow are not automatically repaired; restart, partial-dispatch, concurrency and watermark integrity acceptance remain incomplete. **NOT READY**.


### Shared slot-processing serialization increment — 2026-11-29 (CI pending)

The PR #87 notification worker and watermark range reconciler now use the coordinator's shared asyncio reconciliation lock, preventing their normal processing paths from concurrently dispatching slot transactions. Worker slot processing was refactored into a helper under the lock; range fetch failures now persist the slot as unresolved before propagating failure.

Head commits: `f23eeac08ac420f50c4dc52a9c089775ced24c55` (serialized worker) and `fe9475d0f9ac9f94500b745c736ac0ebf723e386` (persist range fetch failures). This source increment is not yet CI-verified. Review/test concerns remain, including automatic repair of unresolved/overflow slots, per-slot coverage completeness before watermark advancement, and crash atomicity around downstream dispatch versus ledger persistence. **NOT READY**.


### Slot-result validation and bounded repair enqueue — 2026-11-29 (CI pending)

PR #87 now validates range-fetcher output type, slot types, bounds and duplicates before processing, and adds a bounded `retry_unresolved(limit)` method that requeues unresolved slots into the existing worker queue. Tests were added for malformed/duplicate range output and bounded repair queueing. This does not constitute automatic repair scheduling: the method requires a caller to invoke it, and integrity coverage/watermark certification remains unresolved. CI pending for these commits. **NOT READY**.


### Quarantine-state cleanup on repaired slot — CI pending (2026-11-29)

Successful worker recovery now clears the slot's quarantine marker as well as unresolved state; a regression test exercises failed dispatch followed by bounded requeue and successful recovery. Latest PR #87 head is pending validation. **NOT READY**.


### Persisted range coverage record — CI pending (2026-11-29)

Range reconciliation now records the inclusive interval, produced slots, slots absent from the produced-slot response, completed produced slots, and a certification timestamp in the persistent recovery ledger before advancing the watermark. It blocks advancement if any produced slot is not recorded complete. A regression test checks an example range with a skipped slot and verifies the coverage record. This record describes the RPC range result; it is not an independent cryptographic proof of RPC completeness or transactional exactly-once delivery. **NOT READY** pending latest CI and broader recovery acceptance.


### Current continuity head CI and source review — 2026-11-29

At PR #87 head `b7f40c0410488e9c1689bb088ee13c901b3cf0d2`, Python tests (workflow run `46268340977`) and research replay tests (`46268340971`) have completed successfully. The event-driven executable simulation (`46268340965`) is still running; its final conclusion is not yet verified. These passing tests do not establish readiness.

Additional source review of this head found continuity-state coupling defects/risks requiring acceptance tests and implementation correction:

- The live worker marks slots completed in the recovery ledger, but its successful completion does not advance the durable watermark or create range coverage. The range reconciler remains a distinct path and can be invoked without accounting for queued notification slots, despite the shared processing lock.
- `reconcile_range()` can skip a produced slot when `processed_slots` contains true in memory, but that in-memory completion map is not restored from the persistent completed-slot ledger on startup. The persisted completed set is not consistently used as authoritative slot completion.
- A slot's completion record is written after dispatch callback side effects. If a callback partially applies multiple events and then raises, successful transaction signatures/side effects may be partial and the slot is marked unresolved; replaying the remaining block does not provide transactional rollback or a proven downstream event-level idempotency contract.
- `retry_unresolved()` is bounded per call but is manual. No restart-safe automatic repair scheduler or retry-attempt/backoff state is yet integrated with feed intake and range reconciliation.
- A range coverage record certifies only the RPC `getBlocks` response as received and processed, not independent provider completeness; persisted coverage and watermark writes are separate files/operations and are not demonstrated atomic across crash boundaries.

These findings expand acceptance requirements: reconcile live slot completions against the authoritative durable cursor; restore completed/unresolved/quarantined slot state into the processing decision path; establish event-level downstream idempotency or an atomic downstream commit protocol; and test restart/crash at each persistence boundary, queued slots spanning range calls, late/out-of-order feed slots, and automatic repair. Status remains **NOT READY**; no paper observation is started.


### Authoritative slot-state processor increment — PR #87, validation pending (2026-11-29)

- The range reconciler now calls the same serialized slot processor used by the notification worker rather than duplicating block fetch/decode/dispatch logic. The reconciliation lock remains held through this shared processing call.
- Durable completed slots and quarantined slots are restored into the runtime slot cache on coordinator startup; persisted completed-slot membership is checked by the enqueue path and authoritative processor to suppress duplicate completed-slot dispatch.
- Range reconciliation now skips slots already durably completed and certifies coverage using the restored durable completion set, rather than only the bounded runtime cache.
- Added tests for completed-slot restoration across restart, range coverage reusing a previously completed slot without dispatch, and worker/range overlap suppressing duplicate dispatch.

This is a source increment, not a guarantee of atomic downstream dispatch, completeness of RPC range results, or proof of crash-safe watermark/ledger commit. CI is pending. Partial dispatch followed by process failure remains a fundamental replay/idempotency boundary requiring additional tests and design work. **NOT READY**.


### Latest CI failure and correction — 2026-11-29

The latest PR #87 head (`8e593e9ed82aece78ad803ac692bf92df3038a75`) failed Python tests and research replay tests on the same regression: the completed-slot restoration test expected the runtime `processed_slots` cache to be populated after restart, while durable `completed_slots` had been loaded but not reflected in that cache. The implementation was corrected on PR #87 in commit `6ddc62baea6d633f7bf408968088486ba10f4a4f`, restoring runtime cache entries after the cache is initialized. This correction awaits fresh CI validation. **NOT READY**.


### Parallel paper-execution persistence review — 2026-11-29

While CI/recovery validation is pending, reviewed the existing `pumpbot/live_exec_sim.py` and `tests/test_live_exec_sim.py` rather than rebuilding execution primitives. The virtual wallet already models delayed intent matching, reserve-based buy/sell fills, fees/gas, position lifecycle, expiry, and a simple JSONL append writer. Acceptance gap identified: wallet balances, pending intents, positions, and fill state are in-memory; the JSONL helper appends records but does not itself provide event-key deduplication, transactional recovery, or state restoration. This is a review finding, not a validated implementation. Simulator persistence/restart and event-idempotency tests must be added before the observation gate. No real order execution is involved.


### Corrected authoritative slot-state CI — 2026-11-29

The corrected PR #87 head `6ddc62baea6d633f7bf408968088486ba10f4a4f` has completed all three observed pull-request workflows successfully: Python tests, research replay tests, and the sniper event-driven executable simulation. This validates the CI correction at this commit, not the outstanding recovery acceptance requirements or paper-trading readiness. The PR remains open. **NOT READY**.


### Runtime duplicate-event enforcement review — 2026-11-29

Source inspection of `pumpbot/sniper_event_audit.py` and `Sniper.on_events()` identified a protection gap: the audit identifies duplicate/conflicting `(signature, event_index)` envelopes, but the Sniper callback currently records the audit result and continues into strategy handling. Audit detection alone does not enforce event idempotency. This is a source-review finding; no code change or test claim is made here. Acceptance requirements now explicitly include downstream duplicate/conflict rejection before strategy state mutation, bounded retention with restart semantics, and tests covering repeated exact events and conflicting payloads. Avoid retrying quarantined slots until downstream side effects are idempotent. **NOT READY**.


### Duplicate-event rejection patch submitted — 2026-11-29

Draft PR #89 (`feat/sniper-event-idempotency-enforcement`, commit `3cb4d359ffec1afbfafdf01988e85783866cab75`) adds a rejection branch in `Sniper.on_events()` for audit-detected repeated signature/event-index envelopes (exact duplicates or conflicting payloads), logging the rejection and skipping downstream strategy handling. Ordering warnings are not used to suppress events. CI had not yet reported runs at documentation time; implementation remains pending validation. The guard uses the existing bounded in-memory audit and therefore is not restart durable or atomic. **NOT READY**.


### Duplicate-event rejection patch regression — 2026-11-29

CI for PR #89 commit `3cb4d359ffec1afbfafdf01988e85783866cab75` failed 3 existing strategy tests (181 passed, 2 skipped). Review of failures shows the proposed suppression used the event-integrity audit's `(signature,event_index)` duplicate classification, but event index is assigned per callback and resets between callbacks. Legitimate decoded events of one transaction signature delivered separately can therefore be falsely suppressed. The suppression branch was removed in commit `061a0693375a35b854036bae6fd8c8d38000c041`. This PR no longer claims runtime duplicate rejection; fresh CI is pending. The audit must not be used as a dispatch suppression key until a stable transaction event identity/index across callback boundaries is established. **NOT READY**.


### Main-branch recheck — 2026-11-29 (post-PR #89 correction)

A fresh inspection of `main` confirms `pumpbot/forward_recovery.py` is still the earlier worker implementation; the durable confirmed-slot continuity work in PR #87 is not merged. Do not assume that branch's persistence, serialization, or range reconciliation is active in main. On the main implementation, failed dispatch sets `processed_slots[slot] = False` and prevents immediate reprocessing via its in-memory slot cache, but this is not restart durability or atomic event application. The coordinator has no durable event ledger, watermark, coverage ledger, or automatic gap-repair loop. A queue overflow only emits telemetry and does not persist a repair task. This means source delivery gaps remain possible.

PR #87's CI on corrected commit `6ddc62baea6d633f7bf408968088486ba10f4a4f` is verified green (Python tests, research replay, Sniper event simulation), but it remains unmerged. Its implementation also remains insufficient for acceptance: per-signature state is not atomic with downstream callback application, partial dispatch can be replayed/duplicated or leave a slot permanently quarantined, retry scheduling is manual, and watermark/coverage writes are separate files. Keep PR #87 open for review and targeted fixes; do not merge as-is.

PR #89 duplicate-suppression attempt was closed unmerged. The correction commit's Python tests passed, but no valid event-level suppression mechanism has been accepted. Event index identity needs to be stable across callback boundaries before it can serve as an idempotency key.

**Current status: NOT READY for one-hour paper observation.**

### Virtual wallet restart persistence increment — 2026-11-29

Draft PR #90 (`feat/virtual-wallet-state-persistence`) adds schema-versioned VirtualWallet snapshot/restore and atomic local JSON replacement, with tests for restoring a pending sell/open position and completed trade accounting. This is a reusable primitive, not connected to Sniper lanes yet. CI status pending. Observation remains NOT READY; integration, multi-lane state management, event idempotency and crash-consistent event-to-wallet processing remain unverified.


### Wallet persistence validation and snapshot hardening — 2026-11-29

PR #90 (`a6bbdc478678248a9e1587e6e7ad13f99f7185bd`) passed Python tests and research replay tests. It adds schema-versioned snapshot/restore and atomic local JSON replacement for the virtual wallet, but is not connected to the four Sniper lanes or the canonical forward-feed dispatch path.

PR #91 (`248b7ba552f8663fb6514078945964ed032edbac`) also passed Python tests and research replay tests. It adds restore validation for financial state, position and pending intent consistency, and malformed order/fill histories. These tests validate the current primitive but do not demonstrate transactional event-to-wallet application or recovery across process crash boundaries.

Next: integrate persistence with the existing paper-only lanes using stable event identities and crash-safe replay/application semantics, and add multi-lane restart acceptance tests. Continuity PR #87 remains open and unmerged. **NOT READY** for one-hour observation.


### Transaction ledger restart-quarantine correction — 2026-11-29

PR #92 adds the standalone durable transaction dispatch ledger. The restart-quarantine modification introduced a syntax/logic regression because newline escapes were written literally in a source comment, resulting in CI failures (3 failed, 193 passed, 2 skipped). The source was corrected on the PR branch in commit `ac7a29ef1a5f9c58749e9e2729672e7b01627a41`; fresh CI is pending. This primitive remains unintegrated with forward recovery and lane state, and must not be considered acceptance-ready.


### Dispatch ledger CI expectation correction — 2026-11-29

CI on PR #92 commit `5d80f8c2a0203fb78016a2a503ba0f1e107674e1` failed one focused test in each workflow: restart correctly returned `quarantined`, but the test still asserted `claimed` (195 passed, 2 skipped). The assertion was corrected in commit `f2db99c76e913158ffb664436961527d85ddccac` to expect and verify persisted quarantine on a second restart. CI for this corrected commit has not yet been verified. PR #92 remains unmerged and is a standalone primitive only.
