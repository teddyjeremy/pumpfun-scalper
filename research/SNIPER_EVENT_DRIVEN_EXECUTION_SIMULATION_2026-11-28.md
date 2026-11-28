# Sniper event-driven executable-value simulation — final corrected results (2026-11-28)

## Status and decision

<badge label="Research only — not production-ready" color="warning" />

The final corrected replay completed successfully in [workflow run 46184492413](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46184492413). The code and bounded reconstruction workflow were merged in [PR #69](https://github.com/teddyjeremy/pumpfun-scalper/pull/69), merge commit `d65f984c676763c0623cffe1904f969c62cb947f`.

**Decision: do not deploy this candidate with live funds.** The two complete source sessions, Runs 16 and 17, are both negative under the same executable-value model. The positive pooled total appears only when the incomplete Run 15 partial session is included.

This report supersedes the earlier first-pass results in this file and in [SNIPER_EVENT_DRIVEN_EXECUTABLE_SIMULATION_RESULTS_2026-11-28.md](SNIPER_EVENT_DRIVEN_EXECUTABLE_SIMULATION_RESULTS_2026-11-28.md). The earlier log-only reserve-gap conclusions were incomplete.

## Fixed strategy and execution model

No strategy thresholds were retuned during the corrected replay.

- Existing V2 three-transaction candidate: signal, confirmation, then execution.
- Fixed execution-transaction gross-buy gate: at least 1.0 SOL.
- One $10 accounting wallet per source session, $1 stake, one position maximum.
- SOL/USD reference: $71.69; round-trip gas assumption: $0.0285.
- 500ms response-delay assumption; entry and exit fills require a complete transaction in a strictly later slot.
- Entry order expires 3 seconds after the configured response-delay threshold.
- Exact integer Pump curve buy/sell quotes and observed protocol/creator fee rates.
- TP at +20% executable liquidation return; stop trigger at -12%; maximum hold 30 seconds from actual entry-fill callback time.
- Every complete transaction on each candidate mint is replayed against counterfactual reserves; trigger and exit fill are separate events.
- Exit fills wait for the response delay and the first eligible later-slot complete transaction.
- Gas is deducted only when an exit fills. No forced liquidation at capture end.
- Cross-mint wallet scheduling uses recorded global observation sequence and callback timestamps across the selected 90 candidate-mint streams, not a full all-chain replay.

The 500ms delay and 3-second order timeout are model assumptions, not measured signed-transaction or leader-inclusion latency.

## Final corrected session results

| Metric | Run 15* | Run 16 | Run 17 |
|---|---:|---:|---:|
| Source complete | No | Yes | Yes |
| Candidates | 51 | 10 | 29 |
| Entries filled | 47 | 10 | 15 |
| Closed trades | 47 | 10 | 14 |
| Wins / losses | 36 / 11 | 1 / 9 | 5 / 9 |
| Win rate | 76.6% | 10.0% | 35.7% |
| Net realized P&L | +$3.842970 | -$0.373003 | -$2.727459 |
| Profit factor | 2.010548 | 0.219849 | 0.404198 |
| Max drawdown | $2.072322 | $0.376513 | $4.637077 |
| Ending cash | $13.842970 | $9.626997 | $6.272541 |
| Ending equity | $13.842970 | $9.626997 | $6.613415 |
| Longest loss streak | 2 | 5 | 3 |

*Run 15 is an incomplete source capture. Its +$3.842970 result is partial-session evidence and must not be treated as a complete-session return or forecast.

Run 17 ended with one OPIUMBIRD position whose stop-loss exit was pending but had no eligible later-slot fill before capture end. Its path remained valid; the last observed executable liquidation value was about $0.340874. No forced exit was invented. That position is not included in realized P&L.

### Pooled outcomes and the correct interpretation

Across the three separate session simulations:

- 71 closed trades: 42 wins and 29 losses.
- Pooled realized P&L: +$0.742508.
- Pooled profit factor: 1.083816.

This is not one continuous wallet curve. The pooled positive result is driven by the incomplete Run 15 partial session.

The decision-relevant comparison is the two complete sessions only:

- Runs 16–17: 24 closed trades, 6 wins and 18 losses (25% win rate).
- Combined realized P&L: **-$3.100462**.
- Combined gross profit: $1.955448; gross loss: $5.055910.
- Combined profit factor: **0.386765**.

Run 16 and Run 17 are both individually negative. Therefore the corrected replay does not establish a profitable edge, and no defensible daily or monthly profit estimate can be made.

## Data-integrity correction: Pump event CPI

The audit found that log-only decoding missed Pump trade events emitted through Anchor `emit_cpi!` inner instructions. The complete event payload is stored in the confirmed transaction's inner instruction data and survives missing or truncated `Program data:` logs.

The corrected implementation decodes Pump event-CPI instructions and uses them in canonical block-ordered tapes. It does not interpolate reserves or synthesize events.

### Candidate-entry gaps

- The original independent audit covered 19 candidate-entry first-failure cases across Runs 15 and 17.
- The confirmed transaction inner instructions contained 331 target-mint trade events versus 228 rows decoded from logs alone: **103 additional confirmed trade events**.
- Helius and the independent public RPC agreed on the complete event-CPI sequence for all 19 cases.
- When ordered by slot, transaction index, and inner-instruction index, all 19 candidate paths were reserve-continuous.
- The final candidate-entry gap audit reported **0 remaining cases**.

The earlier 19 log-only gaps were therefore incomplete event capture/order diagnostics, not 19 verified losing paths.

### Previously unresolved open-position boundaries

Five unique mint/slot boundaries were independently reconstructed from confirmed blocks. Helius and the independent public RPC agreed on transaction order and target trade events; each corrected path was continuous:

| Session | Token | Slot | Confirmed target trade events |
|---|---|---:|---:|
| Run 15 | FROG | 474668102 | 17 |
| Run 15 | FROG | 474668048 | 18 |
| Run 15 | AI | 474672587 | 29 |
| Run 17 | FREEFALL | 474991353 | 61 |
| Run 17 | LEANSOL | 474986380 | 19 |

The AI row appeared twice in the audit input, but it is one unique mint/slot boundary and was reconstructed once in the canonical target set.

These corrections recovered complete event paths for the affected windows. The final replay no longer reports the previous Run 15 FROG / AI or Run 17 FREEFALL / LEANSOL reserve-path invalidations. No reserve interpolation or synthetic events were used.

## Validation and artifacts

- [Final corrected simulation workflow run 46184492413](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46184492413): success.
- Python tests: success.
- Research replay tests: success.
- Final event-driven simulation and candidate-gap audit: success.
- Artifact: `sniper-event-driven-executable-simulation`, artifact ID `15279402088`.
- PR #69 merged: [Rebuild every audited mint-slot before final sniper replay](https://github.com/teddyjeremy/pumpfun-scalper/pull/69).

The artifact contains the initial, second-pass, final and final-open-position-corrected JSON/Markdown summaries; per-session candidate, trade and equity CSVs; confirmed-block candidate-gap audits; open-position audits; and slot-order reconstruction reports.

## Limitations

- This is a historical execution proxy, not a signed transaction or confirmed leader-inclusion simulation.
- Actual signing time, RPC submission/acknowledgement, priority-fee competition, landing probability, failed/expired submissions, confirmation latency and rent/account-creation costs are not fully modeled.
- Only selected candidate-mint streams are merged for wallet scheduling. This is not a complete all-chain replay.
- Run 15 is incomplete and cannot validate a full session, despite its positive partial result.
- The complete Runs 16–17 are negative under the fixed model.

## Next decision

Do not run another broad parameter sweep and do not promote this candidate to live trading. The current candidate has failed the complete-session executable replay test.

If the research continues, it should start from a genuinely new, independently justified edge hypothesis, not another threshold variation of the current V2 sequence. A forward paper telemetry run could measure signing, submission, landing and confirmation behaviour, but that would measure execution infrastructure—not rescue the negative strategy evidence.

