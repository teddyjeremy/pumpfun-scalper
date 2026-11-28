# Sniper event-driven executable-value simulation — 2026-11-28

## Status

- Research-only simulator; no live runtime strategy changed.
- Simulator workflow: [Run 46168499635](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46168499635)
- Pull request: [#43 — event-driven executable-value simulator](https://github.com/teddyjeremy/pumpfun-scalper/pull/43)
- Inputs: final reprocessed observation artifacts for source Runs 15, 16 and 17.
- Source Run 15 is incomplete and remains partial-session evidence.

## Fixed model

- Existing V2 three-transaction signal → confirmation → execution candidate.
- Existing execution gate: at least 1.0 SOL gross buys in the execution transaction.
- One $10 accounting wallet per observation session; one $1 position maximum.
- SOL/USD reference: $71.69; round-trip gas: $0.0285.
- Entry and exit response delay: 500 ms.
- Entry/exit fill proxy: final event of a complete transaction in a strictly later slot, observed after the response-delay threshold.
- Entry order expiry: 3 seconds after the 500 ms response-delay threshold. This is an explicit simulation assumption, not a measured transaction timeout.
- TP: +20%; SL: -12%; timer: 30 seconds from actual entry fill callback time.
- TP/SL decisions use executable full-position curve liquidation proceeds after each complete transaction, net of observed sell-side protocol and creator fees. Gas is deducted only when an exit fills.
- Every post-entry transaction on the position mint is replayed against counterfactual reserves using the existing exact integer Pump quote and reserve-transition helpers.
- No forced liquidation at capture end. An invalid reserve path makes current executable equity unavailable.

## Results

| Session | Source status | Candidates | Entries filled | Closed | W/L | Net realized P&L | Profit factor | Max drawdown |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Run 15 | Incomplete | 51 | 3 | 2 | 2/0 | +$0.534654 | n/a | $0.623567* |
| Run 16 | Complete | 10 | 10 | 10 | 1/9 | -$0.373003 | 0.219849 | $0.376513 |
| Run 17 | Complete | 29 | 2 | 1 | 1/0 | +$1.153457 | n/a | $0.620783* |
| **Pooled closed trades** | Separate sessions | **90** | **15** | **13** | **4/9** | **+$1.315108** | **3.750602** | Not pooled |

`*` Run 15 and Run 17 drawdown is measured only through the last valid curve state. A reserve-path failure made subsequent executable equity unavailable. These are not full-session drawdown guarantees.

The pooled figure is the sum of closed-trade outcomes from three separately reset $10 session simulations. It is not a continuous wallet curve. Fifteen entries were filled; thirteen were closed; two positions remained unresolved at capture end because their curve paths became invalid.

### Trade ledger

| Session | Token | Exit trigger | Realized P&L | Hold time |
|---|---|---|---:|---:|
| Run 15 | BLUR | Take profit | +$0.23832 | 4.47s |
| Run 15 | Holly | Take profit | +$0.29633 | 2.31s |
| Run 16 | NVIDIA | Time cap | -$0.03862 | 30.65s |
| Run 16 | PoNZI | Stop loss | -$0.13507 | 1.98s |
| Run 16 | NVIDIA | Time cap | -$0.02805 | 30.77s |
| Run 16 | Anthropic | Time cap | -$0.03647 | 30.58s |
| Run 16 | NVIDIA | Time cap | -$0.03246 | 30.54s |
| Run 16 | snowfall | Take profit | +$0.10511 | 0.93s |
| Run 16 | Anthropic | Time cap | -$0.06717 | 37.99s |
| Run 16 | NVIDIA | Time cap | -$0.05112 | 32.41s |
| Run 16 | NVIDIA | Time cap | -$0.03438 | 32.19s |
| Run 16 | GitHub | Time cap | -$0.05477 | 47.35s |
| Run 17 | Anthropic | Take profit | +$1.153457 | 28.96s |

Hold times can exceed 30 seconds because the timer starts at entry fill, then the exit must still wait for the response delay and an eligible later-slot transaction.

## Unresolved positions — not counted as realized P&L

| Session | Token | Pending exit | Last valid executable liquidation quote | Path failure |
|---|---|---|---:|---|
| Run 15 | FROG | Stop loss | ~$0.50818 | Reserve gap at observation sequence 45176, slot 474668102 |
| Run 17 | LEANSOL | Stop loss | ~$0.47625 | Reserve gap at observation sequence 114936, slot 474986380 |

Those quotes are stale last-valid values, not current executable proceeds. They must not be added to realized P&L or used as final equity. Both positions had reached a stop-loss trigger but could not be safely replayed to a later-slot exit fill.

The Run 15 gap occurs between same-slot events without reconstructed block transaction indices. The Run 17 gap occurs across a same-slot block-order jump (transaction indices 139 to 142). In both cases, the captured reserve path is discontinuous; the simulator correctly refuses to fabricate an exit.

## Candidate scheduling

- Run 15: 45 candidates arrived while the wallet was occupied; 2 entry paths failed reserve validation; 1 entry timed out.
- Run 16: all 10 candidates entered and closed sequentially.
- Run 17: 23 candidates arrived while the wallet was occupied; 4 entry attempts expired without an eligible fill.
- Across the sessions, 90 candidates produced 15 entries, 13 closed trades and 2 unresolved open positions.

## Profit interpretation

The pooled +$1.315108 is highly concentrated. The Run 17 Anthropic winner alone contributed +$1.153457. Excluding it, the other 12 closed trades total only **+$0.161651** (3 wins / 9 losses; profit factor approximately 1.338). Run 16 by itself lost **-$0.373003** with a 10% win rate.

Therefore this is not yet evidence of a robust or production-ready profit edge. The positive pooled result depends heavily on one exceptional winner, Run 15 is incomplete, and two open positions could not be marked with current executable values. The strategy remains research-only.

## Data and execution limitations

- The 500 ms response delay and 3-second entry expiry are assumptions, not measured signed-transaction execution latency.
- This is not a signed transaction, leader-inclusion or confirmed-fill simulation. It does not model actual priority-fee competition, transaction landing probability, failed submissions, blockhash expiry behaviour, rent/account creation timing or all SOL/USD changes.
- The cross-mint wallet schedule uses the captured global `observation_sequence` and `observed_at_epoch` for the selected candidate-mint streams. It does not replay every non-candidate mint on the chain.
- Per-mint reserve continuity is validated. Where the captured tape has a reserve gap, the position is left unresolved instead of using an invented price.
- The three session results are separate $10 simulations. Pooled P&L is descriptive only, not a continuous multi-session wallet result.

## Output artifacts

The workflow artifact `sniper-event-driven-executable-simulation` from Run 46168499635 contains:
- JSON summary and full trade/candidate/equity ledgers.
- Per-session CSVs for trades, candidates and equity.
- Markdown summary report.


## Follow-up audit

The follow-up chronology, feed-delay and reserve-gap investigation is documented in [SNIPER_EXECUTION_MODEL_AUDIT_2026-11-28.md](SNIPER_EXECUTION_MODEL_AUDIT_2026-11-28.md). It does not repeat the earlier strategy tests or retune the candidate.

The simulator now rejects callback-time or slot regressions against observation_sequence and treats invalid liquidation marks as unavailable equity instead of returning cash alone. The existing selected candidate streams passed the chronology check.

The two unresolved reserve gaps are now under a targeted confirmed-block audit:
- Run 15 FROG, slot 474668102. This slot was not included in the previous canonical reconstruction because that scan covered old closed latency-lane trade windows, not this open event-driven position.
- Run 17 LEANSOL, slot 474986380. This slot was fetched previously; the confirmed block had 208 transactions, 10 without logs and 13 decoded target-mint trade events across the selected mint set. The earlier report did not preserve the per-index detail needed to explain the reserve jump.

The targeted audit checks both boundary signatures, target-mint account references, missing logs and decoded canonical trade events. It will not interpolate missing reserves. The strategy remains paper-only pending that result and forward execution telemetry.
