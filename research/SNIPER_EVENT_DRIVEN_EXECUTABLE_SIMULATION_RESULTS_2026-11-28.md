# Sniper event-driven executable-value simulation — final corrected replay (2026-11-28)

<badge label="Final corrected replay" color="success" /> This report supersedes the earlier log-only event-driven simulation results in this file. The strategy rules and execution assumptions were not changed; the event tape was corrected using confirmed Pump inner event-CPI instructions.

## Executive result

The confirmed-block audit identified a data reconstruction defect: Pump trade events emitted through Anchor `emit_cpi!` inner instructions were missing from some transaction logs. Helius and an independent Solana public RPC agreed on canonical transaction order and the complete event-CPI sequence. The corrected tape restores the missing trades without interpolation or synthetic events.

- All **19 previously identified candidate-entry reserve-gap paths** now reconstruct continuously.
- The final candidate-entry gap audit reports **zero remaining reserve-gap cases**.
- Five unique open-position boundary cases were independently confirmed and reconstructed continuously: Run 15 FROG (two mints), Run 15 AI, Run 17 FREEFALL, and Run 17 LEANSOL.
- The final tail rebuild resolves the Run 15 AI path. Run 15 closes all 47 filled trades.
- Run 17 ends with one OPIUMBIRD position whose path is valid, but whose stop-loss exit did not fill before capture ended.

The data-quality correction is complete for the audited paths. It does **not** establish that the strategy has a repeatable profitable edge.

## Confirmed event-CPI data issue

The prior canonical tape decoder relied on `Program data` log lines. Some successful Pump transactions contain more trade events in their inner instructions than are present in their logs. In the audited examples, one transaction could have four to six inner trade events while only three were available through the log parser.

The corrected reconstruction:

1. Resolves top-level and inner instruction program IDs, including address-table-loaded program IDs.
2. Decodes Anchor event-CPI payloads emitted by the Pump program.
3. Uses the complete event-CPI sequence when present and falls back to logs when no recognized Pump event-CPI payload exists.
4. Orders events by confirmed block transaction index and inner instruction order.
5. Replaces only the audited mint/slot rows in the existing tape.

No reserve interpolation, invented events, or forced exits were used.

### Independent source agreement

Helius and PublicNode returned identical decoded event-CPI sequences for the 19 candidate-gap cases. Replaying the recovered events in transaction/instruction order restored reserve continuity for all 19.

The open-position audit also confirmed matching Helius/PublicNode transaction order, target event rows, and continuous reserve paths for these five unique boundaries:

| Run | Mint / symbol | Slot | Confirmed target events | Result |
|---|---|---:|---:|---|
| 15 | FROG — `9VfNW5e5uSFU1arqptzQAi9BHJknAFFB8ZTihDHBpump` | 474668102 | 17 | Continuous |
| 15 | FROG — `G26dnSXYHeNe7av3csoddg2AHDAMeJ3rxbPjCj6npump` | 474668048 | 18 | Continuous |
| 15 | AI — `Ds2pdoqNyrdfJjEdiz4RVdL2mgYouccFpucCqmVypump` | 474672587 | 29 | Continuous |
| 17 | FREEFALL — `GMHegGzw1WZ5vyAsw3FFPoqB5iL3Gfy8vSmUfMxwpump` | 474991353 | 61 | Continuous |
| 17 | LEANSOL — `83pohRaaQtTFzY9p1D6rYhmJnr5knE5MkLvZU1EUpump` | 474986380 | 19 | Continuous |

The Run 15 AI boundary was between observation sequences 117954 and 117955. Its full observed tail was rebuilt after the final simulation exposed the open position. The final corrected replay no longer reports an invalid AI curve path.

## Fixed simulation assumptions

These remain unchanged from the earlier event-driven model:

- Existing V2 three-transaction candidate sequence and fixed gross-buy execution filter of at least 1 SOL.
- One $10 wallet, $1 stake, and one open position maximum.
- 500ms response-delay assumption.
- Entry fill requires a complete transaction in a strictly later slot; entry order expires 3 seconds after the response-delay threshold.
- Exact integer Pump curve buy/sell quotes and observed entry/exit fee rates.
- Take-profit at +20% executable liquidation return.
- Stop-loss trigger at -12% executable liquidation return.
- 30-second maximum hold.
- $0.0285 round-trip gas assumption, deducted only when an exit fills.
- No forced liquidation at capture end.

The simulator merges selected candidate-mint streams by recorded global `observation_sequence` and observed callback time. It is not a full-chain replay and does not model actual signed transaction inclusion.

## Final session results

| Metric | Run 15* | Run 16 | Run 17 |
|---|---:|---:|---:|
| Source capture complete | No | Yes | Yes |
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

*Run 15 remains an incomplete source capture. Its 47 closed trades are useful corrected replay evidence, but the partial capture cannot validate a full session or a stable daily edge.

### Run 17 open position

Run 17 ends with one OPIUMBIRD position:

- 15 entries filled, 14 closed.
- Stop-loss trigger pending at capture end.
- Reserve path is valid; no path error remains.
- Last observed executable full-position liquidation value: approximately **$0.340874** against the original $1 stake.
- No exit fill occurred before the capture ended, so this is not realized P&L and no forced liquidation is recorded.

### Pooled closed-trade summary

Across the three independent session replays:

- 71 closed trades: 42 wins and 29 losses.
- Net realized P&L: **+$0.742508**.
- Profit factor: **1.083816**.

This is a pooled aggregation of closed trade outcomes across separate sessions, not one continuous $10 wallet curve.

The positive pooled number is not evidence of a robust edge. Run 15 is incomplete and contributes +$3.842970. Excluding that incomplete session, Runs 16 and 17 together produce:

- 24 closed trades: 6 wins and 18 losses.
- Net realized P&L: **-$3.100462**.
- Profit factor: **0.386765**.

Both complete sessions are negative. Run 17's unfilled OPIUMBIRD stop-loss is also still open; its last observed liquidation value is a mark, not a confirmed exit.

## Candidate handling and remaining exclusions

| Session | Entry-fill timeouts | Wallet-position-open skips | Reserve-gap skips |
|---|---:|---:|---:|
| Run 15 | 3 | 1 | 0 |
| Run 16 | 0 | 0 | 0 |
| Run 17 | 4 | 10 | 0 |

The final candidate audit found **zero reserve-gap skips**. Entry-fill timeouts and wallet-occupied skips are not counted as losses; they are candidates that did not enter under the fixed execution/portfolio rules.

## Interpretation

1. The event-CPI correction fixes the audited data-integrity issue. The prior log-only results are superseded.
2. The positive pooled closed-trade statistic is driven by incomplete Run 15. It does not survive exclusion of that incomplete session.
3. Run 16 and Run 17, the two complete sessions, are both negative. Run 17 also ends with an unfilled stop-loss position.
4. The current V2 candidate rules have **not demonstrated a repeatable positive edge** under the unchanged executable-value model.
5. No daily or monthly profit estimate is defensible from these three sessions.

## Decision and next work

**Not production-ready. Do not enable live funds.**

Do not repeat the already completed buyer-count, volume-threshold, delay, wallet-guard, HHI, or follow-through sweeps. The next useful work is not another broad parameter grid. If research continues, it should investigate a genuinely different signal/edge using the existing data, then validate it with forward paper telemetry for local decision time, signing, RPC submission, priority fee, leader/slot landing, confirmation, failed/expired submissions, and post-landing executable curve value.

The historical replay remains a counterfactual execution model, not proof of real-world order submission or leader inclusion.

## Reproducibility

- Merged implementation: [PR #69 — Rebuild every audited mint-slot before final sniper replay](https://github.com/teddyjeremy/pumpfun-scalper/pull/69)
- Final corrected simulation workflow: [Run 46184492413](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46184492413)
- Merged commit: `d65f984c676763c0623cffe1904f969c62cb947f`
