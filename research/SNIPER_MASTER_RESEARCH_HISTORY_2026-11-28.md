# Pump.fun Launch Sniper — Master Research History

**Cut-off:** 2026-11-28 | **Scope:** sniper observation Run 1 through Run 17 and the three post-PR40 reprocessing runs.  
**Mode:** paper research and counterfactual historical replay only. No production profitability has been established.  
**Separation:** this is the launch sniper only. The legacy K/B quick-flip scalper is separate and unchanged.

## 1. Purpose and executive conclusion

This is the durable memory of the sniper project: strategy variants, observation history, experiments, results, execution corrections, findings, decisions and remaining limitations. It is intended to prevent repeated research and prevent optimistic paper results from being mistaken for executable performance.

**Current decision: no strategy is approved for live trading.**

What the evidence says:
1. The first-non-creator-buy baseline is consistently poor.
2. Same-transaction multi-buyer participation was a promising early discriminator, but its headline gains were reserve-mark / shadow-lane results, not robust executable evidence.
3. One-position scheduling, transaction-complete signal construction and three-transaction confirmation improved research realism.
4. Wallet-loss guards, cooldowns, flow gates, latency variants and execution-volume filters were tested. Their effects were session-dependent.
5. Exact Pump curve quotes, transaction atomicity, canonical block ordering and delayed later-slot fills materially changed results.
6. The fixed high-conviction candidate with a 1 SOL final execution-buy filter was replayed across Runs 15–17. Run 16 was negative; Run 15 was incomplete; Run 17's profit depended heavily on one exceptional winner.
7. The aggregate strict replay is not robust enough to promote.

This project has produced a useful observation and offline execution-audit framework. It has not established a stable edge after fees, gas, latency and conservative fill selection.

Primary research documents:
- [Research register](SNIPER_RESEARCH_LOG.md)
- [Post-entry follow-through](SNIPER_POST_ENTRY_FOLLOWTHROUGH_2026-11-28.md)
- [Curve absorption and sell recovery](SNIPER_CURVE_ABSORPTION_2026-11-28.md)
- [Consolidated execution candidate](SNIPER_CONSOLIDATED_EXECUTION_STRATEGY_2026-11-28.md)

## 2. Original sniper definition

The isolated paper-only sniper was introduced in [PR #9](https://github.com/teddyjeremy/pumpfun-scalper/pull/9), merged 2026-11-26.

- 60-minute launch discovery plus a 10-minute observation tail.
- $1 fixed paper stake; $10 starting accounting wallet.
- Ignore the creator's initial buy; signal on the first non-creator buy.
- Enter on a subsequent observed transaction, not retroactively on the signal print.
- One open baseline position at a time.
- Take profit +20%; stop trigger -12%; maximum hold 30 seconds, including timer-driven exits.
- Record paper costs and fill assumptions. A -12% stop trigger is not a guaranteed maximum loss because price can gap through it.

[PR #10](https://github.com/teddyjeremy/pumpfun-scalper/pull/10) removed the wallet-balance stop so observation continues for the full session even after losses. This avoids truncating data collection based on P&L.

## 3. Observation register: Runs 1–17

These are source observation runs, not reprocessing workflow runs.

| Run | Source Actions run ID | Started UTC | Status | Contribution |
|---:|---:|---|---|---|
| 1 | 45761336129 | Nov 26 05:24 | Success | First small baseline: 9 entries, 8 closed, 2W/6L, -$0.5773; one remained open. |
| 2 | 45777883484 | Nov 26 07:46 | Success | Early baseline and multi-buyer cohort evidence. |
| 3 | 45802306493 | Nov 26 10:32 | Success | Second multi-buyer cohort observation. |
| 4 | 45817882761 | Nov 26 12:15 | Success | Larger baseline and multi-buyer portfolio comparison. |
| 5 | 45838458774 | Nov 26 14:23 | Success | Transaction-complete multi-buyer and one-position research. |
| 6 | 45854523569 | Nov 26 15:59 | Success | Part of Runs 6–8 high-conviction quality analysis. |
| 7 | 45870046982 | Nov 26 17:42 | Success | Part of Runs 6–8 high-conviction quality analysis. |
| 8 | 45944405900 | Nov 27 05:12 | Success | Part of Runs 6–8 high-conviction quality analysis. |
| 9 | 45953649428 | Nov 27 06:43 | Success | Used in wallet-loss guard retrospective analysis. |
| 10 | 45970517353 | Nov 27 09:03 | Success | Captured for latency / wallet-guard replay. |
| 11 | 45985327171 | Nov 27 10:49 | Success | Captured for latency / wallet-guard replay. |
| 12 | 45997413929 | Nov 27 12:17 | Success | Timer parity and latency replay validation. |
| 13 | 46014359297 | Nov 27 14:15 | Success | First curve-aware replay research. |
| 14 | 46038059133 | Nov 27 16:58 | Success | Exposed transaction-boundary and canonical slot-order issues. |
| 15 | 46055823769 | Nov 27 19:19 | **Failed / incomplete** | Captured data reprocessed later; not a complete independent observation. |
| 16 | 46116613167 | Nov 28 06:26 | Success | Complete observation; 1,053 launches and 102,729 trade events. |
| 17 | 46151642812 | Nov 28 13:50 | Success | Complete observation; latest source observation at this cut-off. |

Source runs: [15](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46055823769) · [16](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46116613167) · [17](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46151642812).

Exact metrics are retained only where the research log or original reports support them. Missing per-run statistics are not inferred.

## 4. Strategy experiments: tests, results and conclusions

### 4.1 First non-creator buy baseline

**Hypothesis:** the first non-creator buy after launch is sufficient to identify a trade.

| Run | Trades | W/L | Net P&L |
|---:|---:|---:|---:|
| 1 | 8 closed | 2/6 | -$0.5773 |
| 4 | 301 | 126/175 | -$17.8034 |
| 5 | 324 | 156/168 | -$3.9356 |
| 16 | 295 | 117/178 | -$20.4627 |
| 17 | 371 | 142/229 | -$28.4820 |

Run 16: 39.66% win rate; average about -$0.0694/trade; 139 stop-loss, 112 take-profit, 2 ordinary time-cap and 42 timer exits. Stop-loss P&L was about -$41.9684; take-profit +$24.7743; timer exits -$3.2686. Worst trade about -$0.6236. Median observed stop-loss move was about -20.64%, materially beyond the configured -12%.

**Conclusion:** reject as a standalone strategy. First buy alone is weak, and the stop trigger is not a realized-loss cap.

### 4.2 Same-transaction multi-buyer signal

**Hypothesis:** at least two distinct non-creator buyers inside the same signal transaction may identify stronger demand.

Runs 2–3:

| Cohort | Trades | Wins | Losses | Reserve-mark P&L |
|---|---:|---:|---:|---:|
| At least 2 distinct non-creator buyers | 124 | 68 | 56 | +$16.9331 |
| Single non-creator buyer | 1,751 | 713 | 1,038 | -$126.0368 |

Run 2: multi-buyer 74 trades, 42W/32L, +$10.9350; single-buyer 941 trades, 385W/556L, -$72.7593.  
Run 3: multi-buyer 50 trades, 26W/24L, +$5.9981; single-buyer 810 trades, 328W/482L, -$53.2775.

Further early results:
- Run 4 multi-buyer signal lane: 45 trades, 29W/16L, +$4.0160; one-position lane: 38 trades, 24W/14L, +$3.3925.
- Run 5 transaction-complete multi-buyer lane: 106 trades, 77W/29L, +$14.9261.
- Run 5 separate multi-buyer lane: 100 trades, 82W/18L, +$19.8261.
- Run 5 one-position multi-buyer: 94 trades, 78W/16L, +$19.3576.

**Conclusion:** promising exploratory cohort split, not executable proof. Early P&L used reserve marks and counterfactual lanes.

### 4.3 Independent shadow versus one-position portfolio

One-position scheduling selected candidates chronologically and skipped overlaps while a position was open.

- Run 2 one-position multi-buyer: 57 selected, +$8.1361.
- Run 3 one-position multi-buyer: 44 selected, +$5.7025.
- Run 4 independent shadow: 801 trades, -$46.2723; one-position multi-buyer +$3.3925.
- Run 5 independent shadow: 885 trades, -$23.2546; one-position multi-buyer +$19.3576.

Broad baseline capacity comparisons were poor:
- Run 4: 1 concurrent 317 trades / -$20.8143; 3 concurrent 681 / -$36.2836; 5 concurrent 788 / -$45.2721.
- Run 5: 1 concurrent 349 / -$4.1451; 3 concurrent 743 / -$17.8182; 5 concurrent 866 / -$22.9027.

**Conclusion:** independent per-mint shadow P&L is not a deployable capital model. One-position scheduling is necessary, but early positive one-position marks still needed realistic fills.

### 4.4 Transaction-complete signal construction

Aggregate all decoded Pump trade events sharing one Solana transaction signature. Require at least two distinct non-creator buyers, positive net SOL flow and no creator sell; use the final transaction state; enter only on a subsequent qualifying transaction.

Run 5 transaction summarizer: 133,196 per-mint transaction summaries, 267 multi-buyer transactions, 1,278 unique mints.

**Conclusion:** this corrected partial-transaction signal construction. Transaction-final reserve marks still are not executable fills.

### 4.5 Three-transaction high-conviction sequence

Sequence:
1. Signal transaction: at least 2 distinct non-creator buyers, positive net SOL flow, no creator sell.
2. Separate confirmation within 3 seconds: at least 2 distinct buyers, at least 0.50 SOL gross buys, positive net flow, no creator sell, at least +5% within-transaction price movement.
3. Third separate execution transaction after confirmation, with positive buy flow and no creator sell.

**Conclusion:** selective and worth testing, but needed execution-lag and curve-cost validation. The original lane used conservative high/low marks and remained a shadow lane.

### 4.6 High-conviction V2 / V3 quality lane

V3 added a maximum 10-second launch age, one entry per mint, 25% TP, existing -12% stop and 30-second max hold.

Runs 6–8 retrospective motivation:
- high-conviction entries later than 10 seconds: 9 trades, 3W/6L, about -$1.03;
- five repeated high-conviction entries on already-traded mints were all losses;
- 10-second age / one entry per mint / 25% TP replay: 122 trades, about +$19.12 versus 130 trades and +$16.37 for V2.

Run 16 fresh validation:
- V2: 12 trades, 2W/10L, -$0.383149.
- V3: 12 trades, 2W/10L, -$0.333365.

Runs 15–17 reserve-mark summaries:
- Run 15*: V2 73 trades, 54W/19L, +$8.2782; V3 72 trades, +$10.4831.
- Run 16: V2 12 trades, 2W/10L, -$0.3831; V3 12 trades, -$0.3334.
- Run 17: V2 53 trades, 21W/32L, -$1.7637; V3 49 trades, -$1.2136.

*Run 15 incomplete.*

**Conclusion:** V3's retrospective uplift was not robustly confirmed. Neither V2 nor V3 was promoted. Do not repeat the 10-second / 25% TP sweep without a new hypothesis.

### 4.7 First-loss signal-wallet guard

Rule: identify the first buyer wallet in the signal transaction; after that wallet's first losing closed trade, block its subsequent signals for the rest of the session.

Runs 6–9 retrospective:
- retained 196 of 232 historical portfolio trades;
- 169 wins / 27 losses;
- +$49.65 versus +$47.64 for original lane (180W/52L).

**Limitation:** retrospective subset, not full sequential reallocation. It could overstate benefit and needed forward shadow/latency validation.

### 4.8 Wallet-loss policies and cooldowns

Compared no lock, lock after one loss, lock after two losses, five-minute cooldown and ten-minute cooldown at 0.5s, 1.0s and 1.5s assumed delays.

**Conclusion:** compare policies on the same tape and sequential one-position state. Retrospective removal of losing wallets overstates the benefit. No wallet policy was promoted.

### 4.9 Latency-aware wallet guard and positive-flow gate

Paired no-lock, wallet-lock and wallet-lock-plus-flow-gate lanes at 0.5s, 1.0s and 1.5s.

Flow gate: execution transaction has at least one buy, positive net SOL flow and no creator sell.

Run 16 mark-based comparison:

| Delay | No lock | Wallet lock | Wallet lock + flow gate |
|---|---:|---:|---:|
| 0.5s | -$1.575731 | -$1.431687 | -$1.225174 |
| 1.0s | -$1.472005 | -$1.404590 | -$0.803425 |
| 1.5s | -$1.163402 | -$1.163402 | -$0.744632 |

Exact curve replay, flow-gated lane:

| Session | 0.5s | 1.0s | 1.5s |
|---|---:|---:|---:|
| Run 15* | +$3.2189 | +$2.5539 | +$1.5017 |
| Run 16 | -$0.7914 | -$0.3886 | -$0.4534 |

Exact curve wallet-lock-only comparison: Run 15 +$3.2210 / +$2.5195 / +$1.2269; Run 16 -$0.9728 / -$0.9451 / -$0.7592 at 0.5s / 1.0s / 1.5s respectively.

**Conclusion:** flow gating improved Run 16 but did not make it profitable; Run 15 was already positive and the gate barely changed its 500ms result. Session effects differ. Latency lanes overlap and must not be added together. No wallet guard or flow gate was promoted.

### 4.10 Execution-quality buy-volume ablation

Held signal and confirmation constant; compared execution gates: control, 0.5 SOL, 1.0 SOL, 2.0 SOL, and 0.5 SOL plus at least two execution buyers.

Reserve-mark results (P&L / trades):

| Run | Control | 0.5 SOL | 1.0 SOL | 2.0 SOL | 0.5 SOL + 2 buyers |
|---|---:|---:|---:|---:|---:|
| 15* | +$8.2899 / 73 | +$5.9845 / 63 | +$5.9845 / 63 | +$6.0467 / 58 | +$5.4602 / 59 |
| 16 | -$0.3835 / 12 | -$0.2168 / 10 | -$0.2168 / 10 | -$0.4107 / 9 | -$0.5246 / 8 |
| 17 | -$1.7664 / 53 | +$2.8658 / 41 | +$3.7829 / 38 | +$3.3629 / 37 | +$3.3629 / 37 |

Complete Runs 16–17: control 65 trades / -$2.1499; 0.5 SOL 51 / +$2.6490; 1 SOL 48 / +$3.5661; 2 SOL 46 / +$2.9522.

**Conclusion:** 1 SOL was the best of tested gates across complete Runs 16–17 and was selected for one fixed exact-curve replay. This was a selection result, not executable proof. No further threshold sweep is justified.

### 4.11 Feed latency and capture quality

Recorded websocket callback receive time, block-timestamp-to-callback latency, negative timestamp differences and reserve snapshots.

**Conclusion:** measure feed/capture timing rather than assume it. Block timestamps have one-second resolution, so negative timestamp differences are not automatically impossible ordering. The candidate's 500ms delay is a model assumption, not measured end-to-end inclusion latency.

### 4.12 Microstructure, buyer concentration and HHI

Explored first-five-second participation, buyer breadth, reserve-normalized flow, short-horizon momentum, delayed later-slot forward marks, top-buyer share and HHI, repeated buyers versus broader participation.

**Conclusion:** diagnostic only. No validated entry-time threshold resulted. Missing forward observations remain missing, not losses. Broad buyer-count/HHI sweeps are already done.

### 4.13 Exit-risk and sell-pressure diagnostics

Measured complete sell transactions between entry and original exit trigger, normalized by prior virtual SOL reserves. Run 16 stop-loss cohort lost about $41.97 versus +$24.77 from take-profit cohort.

**Conclusion:** -12% is a trigger, not a guaranteed realized-loss bound. Trigger, delayed fill and executable liquidation are distinct.

### 4.14 Post-entry follow-through and time-cap paths

The 500ms wallet-lock-plus-flow-gate diagnostic across Runs 15–16 had 26 paths: 10 TP, 4 SL and 12 time-cap.

| Outcome | Median first-3s net flow | Median buys | Median sells | Median distinct traders | Median executable quote at 3s |
|---|---:|---:|---:|---:|---:|
| TP | +4.36 SOL | 10 | 3.5 | 9 | +$0.1200 |
| SL | -2.54 SOL | 5.5 | 5.5 | 6 | -$0.1683 |
| Time cap | +0.16 SOL | 5.5 | 0.5 | 5 | -$0.0472 |

**Lookahead warning:** 8/10 TP and 4/4 SL triggers occurred by 3 seconds. Their 3-second values therefore include post-trigger data. All time-cap triggers were 24–30 seconds after entry. These grouped medians and correlations are retrospective path descriptions, not valid entry-time predictors.

Two eventual TP trades were still negative at 3 seconds. One Run 15 Gemini path first crossed executable breakeven only around 25.78 seconds and ultimately won. A hard 3-second timeout would have discarded a delayed winner.

Trigger-aligned results:
- 10/10 TP paths reached positive executable curve P&L before trigger.
- 0/4 SL paths did.
- 1/12 time-cap paths did.
- 11/12 time-cap paths never recovered to executable breakeven before timer trigger.
- Median P&L at trigger: TP +$0.1788; SL -$0.1910; time cap -$0.0398.
- Median trigger-to-fill wait: TP 1s; SL 0.5s; time cap 6.5s.

Run 16 time-cap analysis: 13 unique mints across overlapping delay lanes; only PoNZI and VOW reached positive executable curve P&L before the trigger; 11 remained negative throughout. Shortening the timer alone is unlikely to fix this failure mode.

**Conclusion:** no simple 3–25 second P&L, flow, buyer-count or checkpoint threshold was validated. Do not repeat these sweeps or add a hard early cutoff based on this sample.

### 4.15 Curve absorption and sell recovery

Run15/Run16 500ms flow-gated lane: 26 distinct mints; 153 adverse sell transactions nested within paths.

| Outcome | Adverse sells | Median sell pressure / virtual SOL reserve | Median spot move | Recovered pre-sell spot before exit |
|---|---:|---:|---:|---:|
| TP | 58 | 0.849% | -1.692% | 69.0% |
| SL | 26 | 2.526% | -4.991% | 23.1% |
| Time cap | 69 | 0.121% | -0.241% | 60.9% |

**Conclusion:** SL paths showed stronger sell-pressure deterioration; time-cap paths looked more like low-activity stalls; TP paths showed stronger buying and sell absorption. Recovery percentage alone is not a rule. This is outcome-labelled retrospective path anatomy, not an entry-time predictor.

## 5. Execution realism: corrections that changed the evidence

### 5.1 Exact Pump curve replay (PR #25)

Models a hypothetical $1 buy and subsequent external buys/sells against counterfactual reserves using integer quote arithmetic, Pump exact-quote-in fee rounding, separate protocol/creator fee rounding, one-lamport buy adjustment and observed fee rates. Assumes $0.0285 round-trip gas. Rejects unsupported cashback, curve completion/migration, missing signatures and unreconciled reserve paths.

Policies:
- **After observed:** optimistic quote immediately after selected observation transaction.
- **Next later slot:** wait through same slot, then fill after first complete transaction in a strictly later slot; same principle for exits.

**Limit:** still counterfactual. No actual signed submissions, leader inclusion, priority-fee competition, failed transaction outcomes, rent timing or guaranteed fills.

### 5.2 Timer parity (PR #22)

Corrected timer transitions so max hold can trigger independently of a new trade arriving for that mint and candidate expiry is applied in the proper order.

**Finding:** timer exits must be state-driven, not dependent on another trade arriving.

### 5.3 Transaction atomicity (PR #27)

A Solana transaction can contain multiple Pump events. Filling after an intermediate inner event would put the hypothetical order inside an atomic transaction.

Run 14 correction:
- one Puds example changed from +$0.04 to -$0.44 when using the final event in a six-event exit transaction;
- corrected 500ms next-later-slot lane changed from 21W/5L, +$1.81 to 20W/6L, +$1.33.

**Finding:** only complete transaction boundaries are fill opportunities. Mid-transaction optimistic results are invalid.

### 5.4 Canonical block ordering (PR #28)

Websocket capture has slot/signature but not necessarily transaction index within slot. Reserve discontinuities made intra-slot order ambiguous. Confirmed blocks are fetched for affected slots and a separate canonical block-ordered tape is reconstructed; raw capture remains unchanged.

Run 14: 12 of 13 unique replay failures first showed reserve discontinuity between different transactions in the same slot; one was cross-slot.

**Finding:** canonical block order is necessary before curve replay; a reserve gap can reflect missing ordering, not necessarily missing events.

### 5.5 Decision-to-fill diagnostics (PR #34)

Recorded entry decision signature, selected entry fill signature, exit trigger signature, exit fill signature and timing/slot gaps.

Run 16: 46 paired lane records, 16 unique mints, 39 entry-decision signatures, 38 entry-fill signatures, 30 exit-trigger signatures, 30 exit-fill signatures. Twelve mints were non-positive in every lane, three mixed, one (VOW) positive in every lane where it appeared.

**Finding:** signal ≠ fill; exit trigger ≠ exit fill.

### 5.6 Version-1 transaction support (PR #39)

Fixed confirmed-block RPC request to support version-1 transactions, improving canonical reconstruction coverage.

### 5.7 Workflow reliability

Duplicate slot reconstruction step removed; slot-reconstruction and curve-replay module invocation fixed; manual reprocessing workflow added; signal-to-fill diagnostics integrated. Workflow success means the analysis ran, not that the strategy worked.

## 6. Fixed candidate carried into the final replay

The fixed candidate is documented in [Consolidated Execution Strategy](SNIPER_CONSOLIDATED_EXECUTION_STRATEGY_2026-11-28.md) and implemented as research-only replay lane in PR #40.

**Entry**
1. SOL-quoted launch only; unsupported cashback and completed/migrated curves excluded.
2. Signal transaction: at least 2 distinct non-creator buyers, positive net SOL flow, no creator sell.
3. Separate confirmation within 3 seconds: at least 2 buyers, at least 0.50 SOL gross buys, positive net flow, no creator sell, at least +5% within-transaction price move.
4. Third separate execution transaction within 3 seconds: at least one buyer and buy, positive net flow, no creator sell, at least 1.0 SOL gross buy volume.
5. One open position, $1 fixed stake, $10 accounting wallet, no wallet-loss cooldown.
6. Wait 500ms after execution callback, then require a complete transaction in a strictly later slot before entry fill.

**Exit**
- +20% TP trigger, -12% stop trigger, 30-second max hold.
- Existing V2 trigger logic.
- Wait 500ms and require a complete transaction in a strictly later slot for exit.
- Timer exit requires a post-timer later-slot transaction.
- No stale forced liquidation when no eligible fill exists.

**Economics:** $1 stake, SOL/USD $71.69, $0.0285 round-trip gas, exact integer Pump curve quotes, observed protocol/creator fees, intervening external buy/sell reserve replay, no additional fixed 1.5% slippage stacked on exact curve impact.

**Critical limitation:** exit decisions still use existing V2 mark-based +20% / -12% / 30-second triggers. Delayed exit fills are curve-quoted, but triggers are not continuously recomputed from executable liquidation value at every transaction. This is not yet a fully event-driven executable-value simulator.

## 7. Latest three reprocessing workflows and results

All three reprocessing workflows completed successfully on commit `94565d22798e22cf9d5864bb46eb535736511aa9`.

| Source observation | Reprocessing run | Artifact name |
|---|---:|---|
| Run 15 | [46163072321](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46163072321) | `sniper-reprocessed-source-46055823769` |
| Run 16 | [46163163655](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46163163655) | `sniper-reprocessed-source-46116613167` |
| Run 17 | [46163202457](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46163202457) | `sniper-reprocessed-source-46151642812` |

Strict **next-later-slot** candidate results:

| Metric | Run 15* | Run 16 | Run 17 |
|---|---:|---:|---:|
| Selected by 1 SOL gate | 51 | 10 | 29 |
| Completed curve trades | 17 | 8 | 5 |
| Skipped / not replayable | 34 | 2 | 24 |
| Wins / losses | 8 / 9 | 0 / 8 | 3 / 2 |
| Win rate of replayed trades | 47.1% | 0.0% | 60.0% |
| Net curve P&L | +$0.121176 | -$0.370167 | +$1.265473 |
| Profit factor | 1.12 | 0.00 | 6.68 |

*Run 15 is incomplete; treat as supporting sensitivity, not a complete independent observation.

Skip reasons:

| Reason | Run 15 | Run 16 | Run 17 |
|---|---:|---:|---:|
| Not later slot | 17 | 1 | 7 |
| Exit trigger before entry fill | 5 | 1 | 10 |
| Reserve gap | 9 | 0 | 5 |
| Timer trigger missing from tape | 3 | 0 | 2 |

Skipped candidates are not losses or wins. Only 30 of 90 selected candidates completed the strict delayed-fill replay.

### Immediate versus strict delayed fill

| Run | Policy | Completed | W/L | Net P&L |
|---|---|---:|---:|---:|
| 15* | After observed (optimistic) | 19 | 11/8 | +$0.432414 |
| 15* | Next later slot | 17 | 8/9 | +$0.121176 |
| 16 | After observed (optimistic) | 9 | 1/8 | -$0.131271 |
| 16 | Next later slot | 8 | 0/8 | -$0.370167 |
| 17 | After observed (optimistic) | 7 | 4/3 | +$0.820760 |
| 17 | Next later slot | 5 | 3/2 | +$1.265473 |

The optimistic policy is a sensitivity bound, not the selected execution model. Differences are not uniformly adverse because the replayable trade sets differ.

### Combined chronological accounting reconstruction

Concatenating the 30 strict next-later-slot completed trades in observation order (15, 16, 17), fixed $1 stake and $10 starting balance:

| Measure | Result |
|---|---:|
| Completed trades | 30 |
| Wins / losses | 11 / 19 |
| Win rate | 36.7% |
| Gross winning P&L | +$2.621230 |
| Gross losing P&L | -$1.604748 |
| Profit factor | 1.63 |
| Net P&L | +$1.016482 |
| Ending accounting balance | $11.016482 |
| Median trade P&L | approximately -$0.0322 |
| Maximum peak-to-trough drawdown | approximately $0.75245 (7.52% of $10 peak) |
| Longest losing streak | 8 |

**Caveat:** this is an accounting reconstruction from completed replay records, not a fully event-driven one-wallet simulator. It carries fixed stake and balance across three datasets in order, but does not simulate every possible on-chain order-submission state.

### Profit concentration

Run 17 Anthropic contributed approximately **+$1.153457**:
- combined net of all 30 trades: +$1.016482;
- excluding that one trade: approximately **-$0.136975** across 29 trades;
- largest loss: Run 15 FROG, approximately -$0.520321.

**Conclusion:** the positive aggregate depends on one exceptional winner. Run 16 lost all eight completed strict trades. The candidate fails cross-session robustness and is not approved for live trading.

## 8. What is established versus unproven

**Established with useful evidence**
- First-buy-only is weak.
- Multi-buyer transaction breadth was a useful exploratory discriminator.
- One-position scheduling matters; independent shadow P&L is not capital-realistic.
- Complete transaction aggregation and transaction-boundary fills are necessary.
- Same-slot and mid-transaction fills can create fictitious profits.
- Canonical confirmed-block order is necessary when websocket tape order is ambiguous.
- Decision-to-fill and trigger-to-fill timing materially affect outcomes.
- Curve fees, price impact and gas can erase reserve-mark gains.
- Runs 15 and 16 had materially different outcomes; session robustness matters.
- Most Run 16 time-cap paths never reached executable breakeven before timer trigger.
- Stop-loss paths showed stronger adverse sell pressure than time-cap stalls in the diagnostic sample.
- The fixed 1 SOL high-conviction candidate is not robust across Runs 15–17.

**Not established**
- A profitable live sniper edge.
- A stable wallet-loss guard or cooldown.
- A universal best latency.
- A valid universal early timeout or flow threshold.
- A guaranteed -12% realized stop.
- Actual on-chain inclusion after 500ms.
- Priority-fee competition, failed transaction outcomes, rent/account timing.
- Fully event-driven TP/SL decisions from executable liquidation value.
- Profitability independent of exceptional winners.

## 9. Research already completed — do not repeat blindly

Broad families already covered:
- first-buy vs multi-buyer cohorts;
- independent shadow vs one-position scheduling;
- transaction-complete buyer aggregation, net SOL flow and creator-sell rejection;
- three-transaction high-conviction confirmation;
- launch-age and repeat-mint restrictions;
- execution buy-volume (0.5 / 1 / 2 SOL) and execution-buyer-count gates;
- first-loss wallet lock, no lock, one-loss, two-loss and cooldown policies;
- 0.5 / 1.0 / 1.5 second latency variants;
- positive post-signal execution-flow gate;
- first-five-second buyer breadth, flow, top-buyer share and HHI;
- reserve-normalized buy/sell activity and short-horizon momentum;
- sell pressure before exit trigger;
- timer parity and stale timer handling;
- same-slot entry/exit integrity;
- multi-event transaction atomicity;
- canonical intra-slot ordering;
- exact curve quote math, reserve continuity and curve-completion exclusions;
- decision-to-fill and trigger-to-fill decay;
- time-cap path anatomy;
- post-entry executable P&L checkpoints, flow, buyer counts and persistence;
- curve sell absorption and pre-sell spot recovery.

A new test must state a specific unanswered question, avoid lookahead, use a distinct holdout, and explain how it differs from this completed work. No more broad parameter sweeps.

## 10. Engineering / PR history

| PR | Focus | Contribution |
|---:|---|---|
| 9 | Baseline sniper | Isolated paper-only launch sniper V1. |
| 10 | Observation integrity | Continue full session after losses; remove wallet-balance stop. |
| 11 | Shadow and timer | Independent per-mint shadow and timer-driven 30s exits. |
| 12 | Multi-buyer signal | Same-transaction distinct-buyer cohort lane. |
| 13 | Portfolio | One-position chronological multi-buyer portfolio. |
| 14 | Transaction intelligence | Complete transaction summaries and positive-flow / no-creator-sell lane. |
| 15 | High conviction | Three-transaction confirmation / execution sequence. |
| 16 | Feed diagnostics | Callback latency and reserve snapshots. |
| 17 | Execution ablation | Execution buy-volume and buyer-count gates. |
| 18 | Quality shadow | 10s launch-age limit, one entry per mint, 25% TP. |
| 19 | Wallet guard | First-loss signal-wallet lock shadow. |
| 20 | Latency | 0.5 / 1.0 / 1.5s wallet-guard lanes. |
| 21 | Paired replay | No-lock vs wallet-lock vs positive-flow gate. |
| 22 | Replay correctness | Timer parity and candidate-expiry correction. |
| 23 | Wallet policies | No-lock, 1-loss, 2-loss, 5m and 10m cooldown ablation. |
| 24 | Microstructure | First-five-second participation, flow, forward marks and execution integrity. |
| 25 | Curve execution | Exact integer Pump curve quote replay. |
| 26 | Exit risk | Sell pressure between entry and exit trigger. |
| 27 | Atomicity | Use final event of a multi-event transaction for later-slot fills. |
| 28 | Canonical order | Confirmed-block transaction ordering for affected slots. |
| 29 | Buyer concentration | Top-buyer share and HHI diagnostics. |
| 30 | Workflow efficiency | Remove duplicate block reconstruction step. |
| 31 | Workflow reliability | Fix slot-reconstruction module invocation. |
| 32 | Reprocessing | Manually reprocess existing observation artifacts. |
| 33 | Workflow reliability | Fix curve-replay module invocation. |
| 34 | Fill diagnostics | Decision, entry fill, exit trigger and exit fill signatures. |
| 35 | Paired curve replay | Curve-aware paired wallet-lock and flow-gate lanes. |
| 36 | Time-cap diagnostics | Paired time-cap path diagnostics; float tolerance and same-slot post-trigger corrections. |
| 37 | Duplicate | Closed as duplicate; no new research method. |
| 38 | Curve path diagnostics | Transaction-boundary curve path and adverse-sell recovery diagnostics. |
| 39 | RPC compatibility | Confirmed-block reconstruction supports version-1 transactions. |
| 40 | Consolidated candidate | Fixed high-conviction 1 SOL candidate, 500ms response delay and later-slot reconstruction. |

Key merged commits: PR35 `14077feca20312775b1c7353d2ffb353f8996e0f`; PR36 `e7afa05c9525f54e67f865d2ca927f51b58ab1c7`; PR38 `014934c870433b5eebb603e426f2ffe37e3a1564`; PR39 `f8747db3064044ae545535971549195203e6d7c7`; PR40 `94565d22798e22cf9d5864bb46eb535736511aa9`.

PR40 is research-only and did not change live strategy runtime behaviour.

## 11. Current decision and next engineering task

**Decision**
- Keep the sniper paper-only.
- Do not promote the fixed high-conviction candidate to live trading.
- Do not start another observation or broad threshold workflow just to produce more tables.
- Do not change the separate K/B strategy.
- Use existing Runs 15–17 data for one realistic historical simulation.

**One useful next task:** build a single-wallet chronological event-driven historical simulator on the existing Run 15–17 tapes. This is not another strategy sweep or observation workflow.

Requirements:
1. Fixed high-conviction entry rules and 1 SOL execution filter; no retuning.
2. One $10 accounting wallet, one open position, fixed $1 stake, no overlap.
3. 500ms response delay and strict later-slot complete-transaction fills.
4. Counterfactual curve reserves updated for every complete transaction in canonical order.
5. TP, stop and timer decisions based on executable liquidation value, not only existing mark-based V2 triggers.
6. Exact Pump fees, creator/protocol fees, price impact and gas.
7. Separate trigger, response delay, eligible fill, failed/unfilled exit and capture-end states.
8. Never force a stale liquidation where no eligible fill exists.
9. Chronological wallet balance, realized P&L, drawdown, exposure and losing-streak ledger.
10. Trade-by-trade and skipped-candidate ledgers with explicit reasons.
11. Report Runs 15, 16 and 17 separately and combined; Run 15 flagged incomplete.
12. Inspect and reuse existing replay code/tests before implementation; do not duplicate the curve quote or canonical-order machinery.

This simulation would improve the historical test but still would not prove live profitability. Actual signed submissions, leader inclusion, priority fees and failed transactions require separate forward execution evidence.

## 12. Primary evidence and links

- [Research register](SNIPER_RESEARCH_LOG.md)
- [Post-entry follow-through report](SNIPER_POST_ENTRY_FOLLOWTHROUGH_2026-11-28.md)
- [Curve absorption report](SNIPER_CURVE_ABSORPTION_2026-11-28.md)
- [Consolidated execution strategy](SNIPER_CONSOLIDATED_EXECUTION_STRATEGY_2026-11-28.md)
- [PR #9 — baseline sniper](https://github.com/teddyjeremy/pumpfun-scalper/pull/9)
- [PR #25 — curve execution replay](https://github.com/teddyjeremy/pumpfun-scalper/pull/25)
- [PR #27 — transaction boundary correction](https://github.com/teddyjeremy/pumpfun-scalper/pull/27)
- [PR #28 — canonical ordering](https://github.com/teddyjeremy/pumpfun-scalper/pull/28)
- [PR #34 — signal-to-fill diagnostics](https://github.com/teddyjeremy/pumpfun-scalper/pull/34)
- [PR #38 — curve path diagnostics](https://github.com/teddyjeremy/pumpfun-scalper/pull/38)
- [PR #39 — version-1 transaction support](https://github.com/teddyjeremy/pumpfun-scalper/pull/39)
- [PR #40 — consolidated candidate](https://github.com/teddyjeremy/pumpfun-scalper/pull/40)
- [Run 15 reprocessing](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46163072321)
- [Run 16 reprocessing](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46163163655)
- [Run 17 reprocessing](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46163202457)


## 13. Full GitHub Actions audit — sniper workflows only (2026-11-28)

This section audits the workflow history from the first dedicated Pump.fun launch-sniper observation through the latest workflow visible at the cut-off. It is deliberately separate from the strategy-result sections above: a workflow execution is not automatically an independent trading experiment.

### 13.1 Scope and counts

The repository Actions API showed 194 total workflow runs across all workflows at the audit time. The sniper-specific workflow families are:

| Workflow | Executions | Successful | Failed | Purpose |
|---|---:|---:|---:|---|
| Pump.fun launch sniper paper observation | 17 | 16 | 1 | Original source data collection (Runs 1–17). |
| Research replay tests | 31 | 26 | 5 | CI/regression tests for sniper research and replay changes. |
| Reprocess sniper paper observation artifact | 12 | 10 | 2 | Reprocess existing observation artifacts with the latest replay/reconstruction code. |
| **Total sniper-specific workflow executions** | **60** | **52** | **8** | Three workflow families above. |

This count excludes the generic Python tests workflow, even when it ran on a sniper feature branch: those are ordinary CI checks and not separate research experiments. It also excludes the older **Helius 1-hour paper observation** workflow Runs 1–6. The checked-in workflow explicitly sets `LANES: K,B`, so those sessions belong to the separate K/B system, not the dedicated launch sniper. Do not fold those six Helius runs into sniper observations.

### 13.2 Original source observations

The authoritative source observation sequence is the 17-run register in Section 3 above. All 17 dedicated sniper observation runs are accounted for:
- Runs 1–14: completed successfully.
- Run 15: workflow conclusion failed, but its artifact was uploaded and later reprocessed; treat it as an incomplete source capture, not a complete session.
- Runs 16–17: completed successfully.

The original observation artifacts are named `pumpfun-launch-sniper-1` through `pumpfun-launch-sniper-17`. The existence of an artifact does not override the workflow conclusion or make an incomplete capture complete.

### 13.3 Research replay test workflow — all 31 executions

These are automated tests of research code, not 31 independent market samples. Repeated runs on the same branch represent code/test corrections and must not be counted as additional strategy observations.

| Replay-test run | Branch / focus | Conclusion | Actions run ID |
|---:|---|---|---:|
| 1 | wallet-policy-ablation | Success | [46013987788](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46013987788) |
| 2 | market-microstructure-audit | Success | [46027631790](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46027631790) |
| 3 | sniper-curve-execution-replay | Success | [46031360211](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46031360211) |
| 4 | sniper-curve-execution-replay | Failure | [46032640049](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46032640049) |
| 5–11 | sniper-curve-execution-replay | All success | [46032763635](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46032763635), [46032978141](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46032978141), [46033009250](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46033009250), [46033033369](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46033033369), [46033135717](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46033135717), [46033149419](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46033149419), [46033174866](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46033174866) |
| 12–14 | sniper-exit-risk-diagnostics | All success | [46036952597](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46036952597), [46037016152](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46037016152), [46037033750](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46037033750) |
| 15 | curve-replay transaction-boundary correction | Success | [46052100460](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46052100460) |
| 16 | canonical slot-order replay | Success | [46052951214](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46052951214) |
| 17 | report-buyer-concentration | Failure | [46054113933](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46054113933) |
| 18 | report-buyer-concentration | Success | [46054180514](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46054180514) |
| 19 | sniper-signal-fill-diagnostics | Success | [46114020955](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46114020955) |
| 20 | paired-flow-curve-replay | Success | [46124615595](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46124615595) |
| 21–23 | timecap-path-diagnostics | All failed | [46137971720](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46137971720), [46138038982](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46138038982), [46144716224](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46144716224) |
| 24 | timecap-path-diagnostics | Success | [46144947871](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46144947871) |
| 25–29 | sniper-curve-path-diagnostics | All success | [46148205401](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46148205401), [46148273019](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46148273019), [46148787720](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46148787720), [46148805128](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46148805128), [46148871248](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46148871248) |
| 30 | versioned transaction slot-order fix | Success | [46160613612](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46160613612) |
| 31 | consolidated execution strategy | Success | [46162456849](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46162456849) |

**What the failed test attempts actually tell us:**
- Replay test #4 failed because the Mayhem V3 non-completing curve fixture was rejected as `unsupported_mayhem_mode`; later curve replay work added the needed support.
- Replay test #17 failed on the expected buyer HHI fixture (expected 0.41, computed 0.34); the subsequent run #18 passed.
- Replay tests #21 and #22 failed on exact floating-point comparisons around 20% and -10% path excursions; the test was changed to use tolerances.
- Replay test #23 exposed a path-boundary bug: post-trigger transactions were included in the pre-trigger excursion calculation (50% observed where 20% was expected). The corrected time-cap path selection was subsequently validated by run #24.
- These were engineering/test failures, not losing strategy runs. The corrected passing runs are the valid regression checkpoints.

### 13.4 Artifact reprocessing workflow — all 12 executions

These runs reran analysis against already captured observations; they did not create new market observations. Runs 1 and 2 both attempted to reprocess source Run 15 and failed at the “Replay latency lanes against the canonical tape” step, although each uploaded a partial reprocessed artifact. Runs 3–12 completed successfully.

| Reprocessing run | Conclusion | Actions run ID |
|---:|---|---:|
| 1 | Failure; partial artifact uploaded | [46112697756](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46112697756) |
| 2 | Failure; partial artifact uploaded | [46112966452](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46112966452) |
| 3 | Success | [46113334606](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46113334606) |
| 4 | Success | [46115827843](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46115827843) |
| 5 | Success | [46123774391](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46123774391) |
| 6 | Success | [46126041140](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46126041140) |
| 7 | Success | [46127205889](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46127205889) |
| 8 | Success | [46149576590](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46149576590) |
| 9 | Success | [46149632280](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46149632280) |
| 10 | Success; source Run 15 | [46163072321](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46163072321) |
| 11 | Success; source Run 16 | [46163163655](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46163163655) |
| 12 | Success; source Run 17 | [46163202457](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46163202457) |

Runs 10–12 are the final exact-curve reprocessing set used in Section 7. The earlier reprocessing executions are workflow history and code-validation iterations; they are not extra independent samples and their outputs must not be pooled with the final reprocessing outputs.

### 13.5 Correct accounting rule for future research

Keep four separate ledgers:
1. **Observation ledger:** Runs 1–17 only; each source tape counted once.
2. **Research-test ledger:** 31 regression workflow executions; used to establish code correctness, never counted as market evidence.
3. **Reprocessing ledger:** 12 workflow executions; multiple reprocess attempts may target the same source tape and must not be counted as new observations.
4. **Strategy-result ledger:** each strategy/replay lane is counted once per source tape and policy; overlapping latency variants and repeated CI runs are not independent trades or sessions.

This audit confirms that the dedicated sniper workflow history starts at Pump.fun launch sniper observation Run 1 (2026-11-26 05:24 UTC). The earlier Helius observation workflow was explicitly K/B-only and is excluded. No additional source observation run before dedicated sniper Run 1 was identified in the repository Actions history at this cut-off.


## 14. Event-driven executable-value single-wallet simulation (2026-11-28)

The next step after the strict fixed-candidate replay was implemented and run against the existing final reprocessed artifacts for Runs 15–17. No new observation workflow or strategy sweep was used.

Full report: [SNIPER_EVENT_DRIVEN_EXECUTION_SIMULATION_2026-11-28.md](SNIPER_EVENT_DRIVEN_EXECUTION_SIMULATION_2026-11-28.md)

### Model

- Existing V2 three-transaction sequence and fixed >=1 SOL execution-transaction gross-buy filter.
- One $10 wallet, one $1 position, one open position maximum.
- 500ms callback response delay; entry and exit fills require a complete transaction in a strictly later slot.
- 3-second entry-order expiry after the response-delay threshold, explicitly an assumed order timeout rather than a measured chain behaviour.
- Exact Pump integer curve buy/sell quotes, observed protocol/creator fees, external transaction reserve replay and $0.0285 round-trip gas.
- TP +20%, SL -12%, and 30-second timer decisions use executable full-position liquidation proceeds after each complete transaction.
- No forced liquidation after capture end. Invalid reserve continuity leaves the position unresolved and makes current executable equity unavailable.

### Results

| Session | Candidates | Entries | Closed | W/L | Net realized P&L | Profit factor |
|---|---:|---:|---:|---:|---:|---:|
| Run 15 (incomplete) | 51 | 3 | 2 | 2/0 | +$0.534654 | n/a |
| Run 16 | 10 | 10 | 10 | 1/9 | -$0.373003 | 0.219849 |
| Run 17 | 29 | 2 | 1 | 1/0 | +$1.153457 | n/a |
| Pooled closed trades | 90 | 15 | 13 | 4/9 | +$1.315108 | 3.750602 |

Two positions remain unresolved:
- Run 15 FROG: stop-loss pending, then reserve gap at observation sequence 45176 / slot 474668102.
- Run 17 LEANSOL: stop-loss pending, then reserve gap at observation sequence 114936 / slot 474986380.

The last valid liquidation quotes (~$0.50818 and ~$0.47625) are stale diagnostic marks, not current executable proceeds. They are excluded from realized P&L and final equity. Drawdown for Runs 15 and 17 is reported only through each last valid curve state; final executable equity is unavailable.

The pooled P&L is highly concentrated: the Run 17 Anthropic winner (+$1.153457) contributes most of the gain. Excluding it, the other 12 closed trades total only +$0.161651 (3W/9L, PF ~1.338). Run 16 alone is negative. This is not proof of a robust edge and does not justify live promotion.

The workflow run and downloadable output artifact are linked in the detailed report. This simulator improves the historical execution model, but actual signing, RPC submission, leader inclusion, priority fees and failed transaction outcomes remain unmeasured.


## 15. Execution-model audit and unresolved reserve-gap follow-up (2026-11-28)

Detailed report: [SNIPER_EXECUTION_MODEL_AUDIT_2026-11-28.md](SNIPER_EXECUTION_MODEL_AUDIT_2026-11-28.md)

No previous strategy experiment was repeated. The follow-up audited the merged event-driven simulator, candidate timeline chronology, callback feed delay, and the two unresolved open-position reserve gaps.

### Chronology and delay evidence

- Across selected candidate-mint streams in Runs 15, 16 and 17 there were zero duplicate observation sequences, zero callback-time regressions and zero slot regressions.
- Raw transaction datasets contain 4, 2 and 3 duplicate sequence values across all mints respectively, but none inside the selected candidate-mint streams.
- Approximate median feed latency from integer-second transaction timestamp to callback was 0.877s, 0.969s and 0.958s for Runs 15, 16 and 17. Timestamp precision is only one second, so these are not millisecond-accurate.
- Median candidate-to-eligible-later-slot event delays in the event simulator were 0.973s, 0.666s and 0.833s. These are observed event delays, not measured signed transaction inclusion.

### Gap evidence

- FROG / Run 15: slot 474668102, observation sequences 45175→45176. The previous canonical slot-order workflow did not fetch this slot because it only scanned prior closed latency-lane trade windows, not this later event-driven open position.
- LEANSOL / Run 17: slot 474986380, observation sequences 114935→114936, canonical transaction indices 139→142. This slot was already fetched and produced 13 decoded target-mint events across the target set, but the report did not retain per-index details to explain the LEANSOL reserve jump.
- A new targeted confirmed-block audit is added for exactly these two slots. It checks boundary signatures, target-mint account mentions, transactions without logs, decoded target trade events and canonical reserve continuity. No gap is interpolated or treated as a fill.

### Simulator corrections

- Candidate-mint timeline now rejects observation-time and slot regressions against observation_sequence.
- Invalid liquidation marks now produce unavailable equity rather than silently returning cash alone (which could erase the open inventory value).
- Regression tests cover both corrections and the targeted audit's missing-event handling.

### Strategy decision

Keep the existing candidate, >=1 SOL gate, one-position policy, stake, TP/SL and time cap unchanged. No further broad parameter sweep is justified. Remain paper-only. The targeted block audit must be reviewed before any curve-path logic is changed. Genuine execution realism still requires forward telemetry for decision, serialization, RPC send/acknowledgement, signature status, confirmed slot and failure reason; the historical feed data cannot provide that.


## 16. Final event-CPI reconstruction and corrected executable replay (2026-11-28)

This section supersedes the earlier event-driven result and unresolved-gap status in Sections 14–15. It did not repeat the earlier strategy sweeps and did not collect new observation sessions.

Primary report: [SNIPER_EVENT_DRIVEN_EXECUTION_SIMULATION_2026-11-28.md](SNIPER_EVENT_DRIVEN_EXECUTION_SIMULATION_2026-11-28.md)  
Results summary: [SNIPER_EVENT_DRIVEN_EXECUTABLE_SIMULATION_RESULTS_2026-11-28.md](SNIPER_EVENT_DRIVEN_EXECUTABLE_SIMULATION_RESULTS_2026-11-28.md)  
Execution-model audit and final resolution: [SNIPER_EXECUTION_MODEL_AUDIT_2026-11-28.md](SNIPER_EXECUTION_MODEL_AUDIT_2026-11-28.md)

### 16.1 Root cause and data correction

The previous reserve-gap audit decoded Pump trade events from `Program data:` log lines only. Pump also stores Anchor `emit_cpi!` event payloads in inner instructions. Those instruction payloads survive missing or truncated logs.

- The 19 original candidate-entry gap cases contained 331 target-mint trade events in inner event-CPI instructions versus 228 log-decoded rows: 103 additional confirmed events.
- Helius and the independent public RPC agreed on the full event-CPI sequences for all 19 cases.
- Rebuilding by confirmed slot, block transaction index and inner-instruction index made all 19 paths reserve-continuous.
- The final candidate-entry gap audit reported zero remaining cases.
- Five unique open-position mint/slot boundaries were independently reconstructed and continuous: Run 15 FROG at slots 474668102 and 474668048; Run 15 AI at slot 474672587; Run 17 FREEFALL at slot 474991353; Run 17 LEANSOL at slot 474986380.
- No reserve interpolation or synthetic events were used.

The earlier 19 gaps were incomplete log/event-order diagnostics, not 19 confirmed losing paths. The event-CPI decoder is now used by canonical block-tape reconstruction.

### 16.2 Final corrected executable-value results

The V2 three-transaction candidate and >=1 SOL execution-buy gate were unchanged. Execution assumptions remained: $10 session wallet, $1 stake, one position maximum, 500ms response delay, 3-second entry timeout after delay, strict later-slot fills, TP +20%, stop trigger -12%, 30-second time cap, observed protocol/creator fees and $0.0285 round-trip gas.

| Metric | Run 15* | Run 16 | Run 17 |
|---|---:|---:|---:|
| Candidates | 51 | 10 | 29 |
| Entries filled | 47 | 10 | 15 |
| Closed trades | 47 | 10 | 14 |
| Wins / losses | 36 / 11 | 1 / 9 | 5 / 9 |
| Net realized P&L | +$3.842970 | -$0.373003 | -$2.727459 |
| Profit factor | 2.010548 | 0.219849 | 0.404198 |
| Max drawdown | $2.072322 | $0.376513 | $4.637077 |

*Run 15 remains an incomplete source capture; its positive partial-session result is not a full-session return.

Pooled across separate sessions: 71 closed trades, 42 wins / 29 losses, +$0.742508, PF 1.083816. This is not a continuous wallet curve. The two complete sessions (Runs 16–17) are the decision-relevant evidence: 24 trades, 6 wins / 18 losses, -$3.100462 and PF 0.386765.

Run 17 ended with an OPIUMBIRD stop-loss exit pending at capture end. Its reserve path was valid, but no eligible later-slot fill occurred before capture end; no forced liquidation was invented.

### 16.3 Decision and next work

**The current candidate is not production-ready and must not be deployed with live funds.** The complete Runs 16 and 17 are individually negative and combined materially negative. The positive pooled result appears only when incomplete Run 15 is included.

Do not repeat the prior buyer-count, SOL-volume, latency, wallet-guard, HHI, follow-through or TP/SL sweeps. The current fixed candidate has failed the complete-session executable replay test. Any further strategy work should begin with a new, independently justified edge hypothesis. A separate forward paper telemetry phase could measure signing, RPC submission, landing and confirmation, but it cannot rescue negative strategy evidence.

Validation: [final corrected simulation workflow run 46184492413](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46184492413), successful; implementation and bounded replay workflow merged in [PR #69](https://github.com/teddyjeremy/pumpfun-scalper/pull/69).
