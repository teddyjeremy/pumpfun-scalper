# Sniper Event-Driven Executable Simulation — Results and Next Actions

Date: 2026-11-28

## Status

The event-driven executable-value replay completed successfully after the verified Run 17 LEANSOL event correction. All three workflow checks passed:

- Python tests: success
- Research replay tests: success
- Sniper event-driven executable simulation: success

The event-correction implementation was merged in PR #51 (merge commit `21e1cec55ca180c6431cb3440aae710ef29fc8e5`). The simulation artifact is from workflow run 46172812518.

This is a research-only historical replay. It does not submit signed transactions and is not a live-fill guarantee.

## Fixed candidate and execution assumptions

No signal thresholds were retuned for this replay. It uses the existing V2 three-transaction candidate sequence and the fixed >=1 SOL execution-transaction buy-volume gate.

- $10 starting wallet, $1 fixed stake, one position at a time
- 60-minute discovery plus existing observation tail as defined in the source runs
- 500ms response-delay assumption
- Entry/exit fills require a complete transaction in a strictly later slot
- Entry order expires 3 seconds after the configured response delay
- Exact integer Pump curve quotes and observed entry/exit fee rates
- TP at +20% executable liquidation return; stop trigger at -12%; 30-second maximum hold
- Counterfactual curve reserves updated for each complete transaction in the candidate-mint tape
- Exit trigger is followed by the response delay; market events continue to move reserves before an eligible fill
- $0.0285 round-trip gas assumption, deducted only when an exit fills
- No forced liquidation at capture end

The simulator merges the selected candidate-mint streams using the recorded global observation sequence and observed timestamps. It does not replay every unrelated mint on the entire chain.

## Session results

| Metric | Run 15* | Run 16 | Run 17 |
|---|---:|---:|---:|
| Source capture complete | No | Yes | Yes |
| Candidates | 51 | 10 | 29 |
| Entries filled | 3 | 10 | 8 |
| Closed trades | 2 | 10 | 8 |
| Wins / losses | 2 / 0 | 1 / 9 | 4 / 4 |
| Win rate | 100% | 10% | 50% |
| Net realized P&L | +$0.534654 | -$0.373003 | +$0.608554 |
| Profit factor | n/a | 0.219849 | 1.570627 |
| Max drawdown | $0.623567** | $0.376513 | $0.818087 |
| Ending cash | $9.534654 | $9.626997 | $10.608554 |
| Ending equity | Unavailable | $9.626997 | $10.608554 |
| Longest loss streak | 0 | 5 | 2 |

*Run 15 is an incomplete source capture. Its two closed winners are not a full-session result. It ends with an open FROG position whose reserve path becomes invalid; the last valid liquidation quote is stale and is not treated as current equity.

**Run 15 drawdown is measured only through the last valid curve state. It is not a full-session drawdown.

### Pooled closed-trade summary

Across the three separate session simulations:

- 20 closed trades: 7 wins and 13 losses
- Net realized P&L: +$0.770205
- Profit factor: 1.49865

This is a pooled trade-outcome statistic, not one continuous wallet simulation. Do not treat it as a continuous $10 account equity curve or use it as a daily/monthly profit forecast.

## Important interpretation

The pooled positive result is not robust evidence of a profitable edge.

- Run 16 is decisively negative: 1 win, 9 losses, -$0.373003, PF 0.22.
- Run 17's +$0.608554 includes one Anthropic winner of +$1.153457. Removing that one trade makes Run 17 approximately -$0.544903.
- Removing the same Anthropic outlier from the pooled total makes pooled P&L approximately -$0.383252.
- Run 17 also has 17 candidates skipped for invalid reserve paths and 4 entry-fill timeouts. Only 8 of 29 candidates produced filled entries.
- Run 15 is incomplete and cannot validate the strategy.

Therefore, the candidate has not earned promotion to live trading. The results are too small, session-dependent, and sensitive to one exceptional winner. No defensible expected daily or monthly profit can be inferred.

## Verified LEANSOL source correction

For Run 17 mint `83pohRaaQtTFzY9p1D6rYhmJnr5knE5MkLvZU1EUpump`, slot `474986380`:

- Helius and Solana public mainnet RPC returned the same canonical transaction-signature order.
- Helius supplied 13 target-mint trade-event rows; the independent public RPC supplied 19.
- Six additional real sell events were recovered from the confirmed block.
- The independent public-RPC target-mint reserve path was continuous.
- The workflow replaced only this mint/slot's Helius event rows with the 19 confirmed public-RPC rows.
- No interpolation or synthetic events were added.

The corrected LEANSOL trade then closed through the event-driven simulator at -$0.696360 net after gas. This replaces an unresolved/stale path outcome with a verified executable-value replay outcome.

The separate Run 15 FROG reserve gap remains unresolved: both Helius and the independent public RPC showed the same discontinuity. The simulator correctly refuses to force a stale liquidation.

## Remaining data-quality exclusions

The latest simulation still reports invalid reserve paths:

- Run 15: 2 candidate paths skipped for reserve gaps (MOURNING and FROG), in addition to the open FROG path that later becomes invalid.
- Run 16: no candidate reserve-gap skips.
- Run 17: 17 candidate paths skipped for reserve gaps, plus 4 entry-fill timeouts.

The Run 17 skipped paths include several repeated symbols but distinct mints. These gaps have not all been independently checked against a second RPC. The LEANSOL repair above fixes one specific completed position's slot; it does not validate every other LEANSOL or other-mint path.

Do not treat these reserve-gap skips as losing trades, winning trades, or evidence of strategy selectivity. They are data/execution paths the simulator could not safely price.

## What this replay established

1. The simulator now uses executable curve liquidation value after each complete transaction rather than relying only on mark-based V2 trigger prices.
2. Entry and exit fills respect the configured response delay and strictly later-slot complete-transaction requirement.
3. The simulator can preserve unresolved positions rather than inventing a stale forced exit.
4. The LEANSOL example demonstrated that a provider event omission can materially change whether a position is considered executable or unresolved.
5. Under the current candidate rules and execution assumptions, Run 16 loses and Run 17's positive result is dominated by one exceptional winner.
6. Historical curve replay still does not prove real-world order submission or leader inclusion.

## Next steps — in order

### 1. Audit remaining reserve gaps before changing strategy

Independently query confirmed blocks for the remaining reserve-gap candidate paths in Runs 15 and 17. Compare:

- Full transaction signature order
- Target-mint trade-event rows and event indices
- Transaction logs and metadata errors
- Previous/next observed boundary signatures
- Reserve continuity after canonical transaction-final event aggregation

Only repair a tape where an independent confirmed-block source proves the missing/incorrect event sequence and the corrected path is continuous. Keep gaps that both providers confirm as discontinuous unresolved. Do not interpolate reserves or invent missing trades.

### 2. Rerun the exact same simulator after verified data repairs

Do not retune the strategy or change thresholds during this rerun. Preserve the same $1 stake, 500ms response delay, later-slot fill policy, TP/stop/time cap, fees, and wallet rules so the only difference is verified source-data correction.

Publish per-run and pooled results, full candidate/trade ledgers, equity/drawdown curves, and a before/after delta report. Keep Run 15 visibly marked incomplete.

### 3. Decide whether the candidate deserves forward paper execution

Only if the corrected replay remains positive without depending on one outlier and the data-quality exclusions are acceptably low, run a forward paper-execution validation. That validation must record actual local signal time, signing time, RPC submission time, selected priority fee, leader/slot landing, confirmation time, failed/expired submissions, and executable post-landing curve value.

This is the missing evidence for real submission latency and landing probability. It must remain paper-only; do not risk live funds based on this historical replay.

### 4. No repeated experiments

Do not repeat the already completed broad sweeps of buyer count, SOL volume thresholds, delay lanes, wallet guards, HHI, or short follow-through checkpoints. The next work is data integrity, exact replay, and real submission/landing measurement—not another parameter grid.

## Production-readiness decision

**Not production-ready.** The replay is a meaningful improvement in execution realism, but the candidate has not demonstrated a stable, repeatable edge after execution constraints. Continue research-only and paper-only.
