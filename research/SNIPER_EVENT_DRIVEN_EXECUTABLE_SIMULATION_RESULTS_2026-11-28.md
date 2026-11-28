# Sniper Event-Driven Executable Simulation — Final Results

Date: 2026-11-28

**Current decision: research-only; not production-ready.**

This is the final corrected replay after decoding Pump Anchor `emit_cpi!` inner-instruction events, reconstructing all audited mint/slot windows, and rerunning the unchanged simulator. It supersedes the earlier first-pass figures in this document.

Detailed methodology, audit evidence, assumptions and limitations: [SNIPER_EVENT_DRIVEN_EXECUTION_SIMULATION_2026-11-28.md](SNIPER_EVENT_DRIVEN_EXECUTION_SIMULATION_2026-11-28.md).

## Final results

| Metric | Run 15* | Run 16 | Run 17 |
|---|---:|---:|---:|
| Candidates | 51 | 10 | 29 |
| Entries filled | 47 | 10 | 15 |
| Closed trades | 47 | 10 | 14 |
| Wins / losses | 36 / 11 | 1 / 9 | 5 / 9 |
| Win rate | 76.6% | 10.0% | 35.7% |
| Net realized P&L | +$3.842970 | -$0.373003 | -$2.727459 |
| Profit factor | 2.010548 | 0.219849 | 0.404198 |
| Max drawdown | $2.072322 | $0.376513 | $4.637077 |
| Ending cash | $13.842970 | $9.626997 | $6.272541 |

*Run 15 is an incomplete source capture. Its positive partial-session result is not a full-session return or forecast.

Across all three separate sessions: 71 closed trades, 42 wins / 29 losses, +$0.742508 pooled realized P&L, PF 1.083816. This is not one continuous wallet curve and is positive only because the incomplete Run 15 partial session is included.

The two complete sessions are both negative. Runs 16–17 together produced 24 closed trades, 6 wins / 18 losses, -$3.100462 realized P&L and PF 0.386765. This is the decision-relevant result. No defensible daily or monthly profit estimate exists.

Run 17 ended with an OPIUMBIRD position whose stop-loss exit was pending but did not receive an eligible later-slot fill before capture end. Its reserve path was valid; no forced liquidation was invented.

## Reserve-gap audit resolution

The earlier 19 candidate-entry reserve-gap cases were caused by incomplete log-only event decoding. Confirmed Pump inner event-CPI instructions contained 331 target-mint trade events versus 228 log-decoded rows, recovering 103 additional events. Helius and the independent public RPC agreed on the complete event-CPI sequences. All 19 candidate paths became reserve-continuous when replayed in slot / transaction / inner-instruction order.

Five unique open-position mint/slot boundaries were also independently reconstructed and confirmed continuous:

- Run 15 FROG: slots 474668102 (17 events) and 474668048 (18 events)
- Run 15 AI: slot 474672587 (29 events)
- Run 17 FREEFALL: slot 474991353 (61 events)
- Run 17 LEANSOL: slot 474986380 (19 events)

The final candidate-entry gap audit reported zero remaining cases. No reserve interpolation or synthetic events were used.

## Validation

- [Final simulation workflow run 46184492413](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46184492413): success.
- Python tests and research replay tests: success.
- [PR #69](https://github.com/teddyjeremy/pumpfun-scalper/pull/69): merged.
- Final simulation artifact ID: `15279402088`.

## Decision

Do not deploy live and do not repeat the previous broad threshold sweeps. The current fixed candidate failed the two complete-session executable replay test. Any further strategy work should begin with a new, independently justified edge hypothesis; execution telemetry alone cannot rescue negative strategy evidence.
