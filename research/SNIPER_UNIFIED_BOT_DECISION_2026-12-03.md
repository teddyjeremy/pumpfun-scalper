# Unified Sniper: historical decision and one-bot plan

Date: 2026-12-03

**Status: research decision; paper/offline only. No strategy has passed the
available execution evidence. This document is intended to stop the repeated
creation of overlapping strategy lanes.**

## Decision

Build one sniper bot with one signal engine, one shared position manager, one
execution simulator, and one report. Retain historical strategies as read-only
benchmarks. Do not add more parallel live/shadow lanes or broad parameter sweeps.

The available evidence does **not** justify claiming that any entry rule is
profitable. The correct decision is to consolidate the strongest signal
information into one cautious candidate while preserving a no-trade outcome
when the execution edge is not large enough.

## What the historical runs taught us

### Original baseline

Across Runs 1-17, the original first-non-creator-buy baseline recorded 5,114
entries and 5,113 closes, with 2,130 wins and 2,983 losses (41.66% win rate)
and approximately -$287.87 reported net P&L. The baseline was negative in all
17 runs. First outside buy is not a sufficient entry rule.

### Multi-buyer and transaction-flow evidence

Multi-buyer signal cohorts were repeatedly positive in early reserve-mark
reports. This is a useful indication that independent participation contains
information. But those results used counterfactual or mark-based fills and
cannot be treated as executable returns. Same-slot and partial-transaction
assumptions inflated some earlier results.

The three-transaction high-conviction candidate was later replayed with exact
Pump curve quotes and delayed, strictly later-slot entry and exit assumptions.
Runs 16 and 17, the two complete sessions, closed 24 trades: 6 wins, 18 losses,
-$3.100462 net P&L, profit factor 0.386765. Run 15 was incomplete and must not
rescue the result. This candidate is not accepted.

### One-pass raw tape description

The new one-pass archive analysis reads the original SOL-quoted tapes from
Runs 1-17 and produces early-window features at 1, 3, 5 and 10 seconds. It
measures distinct non-creator buyers, non-creator buy SOL, sell SOL, net flow,
creator sells and price extension. It labels each snapshot with the first
observed mark at or after 30 seconds later. These labels are descriptive
marks, not executable fills.

The current one-pass result on the recoverable raw tapes:

- At the 1-second snapshot, 16,035 launches had a 30-second forward mark:
  median -12.08%, mean -4.16%, and 34.4% positive.
- At 3 seconds, 15,925 launches had a 30-second forward mark:
  median -10.58%, mean -3.39%, and 34.4% positive.
- A stable early-demand cohort (price between -5% and +5% of the first mark,
  at least two distinct non-creator buyers, positive net SOL flow, and no
  creator sell) contained 1,020 launches at 1 second and 1,162 at 3 seconds.
  Its 30-second forward marks averaged only +0.54% and +0.11%, respectively;
  medians were -0.66% and -0.65%. Positive outcomes were 36.8% and 37.2%.
- This cohort is less chaotic than the full launch set, but its observed
  follow-through is far below the approximate 8.7% round-trip gross cost
  hurdle estimated in the later market-microstructure work. It is not an
  entry signal by itself.
- Early price extension is a strong warning: launches already more than 5%
  above their first observed mark by the 3-second snapshot had materially
  worse 30-second outcomes than launches remaining within a narrow range.
  This supports avoiding chase entries; it does not establish a profitable
  buy condition.

These results use historical event tapes and second-resolution t_plus fields.
They are not equivalent to exact transaction-receipt timing or an executable
curve replay. Runs 20-28 have newer collector-first schemas and are valuable
for event integrity and execution calibration, but their t_plus coverage is
not directly pooled into this early-run cohort analysis.

## One-bot strategy design

### One collector

Capture all launches, including rejected launches, and all available
transactions. Keep canonical slot/transaction/event ordering, callback
receive time, block time, reserves, fees, creator/trader addresses, and
completeness telemetry. Do not let strategy decisions determine what gets
recorded.

### One signal engine

Use these as features in one decision record, not as separate strategies:

1. Independent non-creator buyer breadth.
2. Net SOL flow and gross buy/sell pressure.
3. Creator sells and creator participation.
4. Price extension from the first observed mark.
5. Reserve depth, curve state and curve-completion status.
6. Event freshness, feed gaps and measured processing/receipt latency.

The first-buy baseline is rejected. Multi-buyer participation is retained as
supporting evidence, not a buy command. Early price extension above the
observed 5% warning region is a chase-risk veto, not a guarantee of safety.

### One entry policy

The bot must not enter merely because a multi-buyer or positive-flow signal
appears. It should wait for a distinct follow-through event after the initial
stable-demand observation. The entry must be eligible only after the measured
response delay and a strictly later slot, then quoted for the actual stake
against the exact curve state. If the expected gross move cannot clear the
full fee, gas, curve-impact and latency hurdle, the decision is **no trade**.

The historical data has not validated a specific pullback/reclaim or
follow-through threshold. Do not invent one and call it proven. Implement the
signal state machine so the condition is explicit and auditable, with the
entry disabled by default until the evidence-backed condition is specified.

### One position and exit manager

Only one shared paper position and balance. Preserve pending-entry/exit,
order expiry, no-fill, later-slot constraints, curve quote validation, and
open-position accounting. Keep TP/SL/time-cap decisions centralized. A stop
trigger is not a guaranteed maximum loss; a missing eligible exit fill must
remain open/unfilled rather than being force-closed at a stale mark.

## One decisive follow-up replay

Before choosing the final entry rule, replay the existing multi-buyer
transaction lane from the two complete sessions (Runs 16 and 17) through the
same exact-curve, 500ms-delay, strictly-later-slot, one-wallet simulator used
for the three-transaction candidate. This is a paired comparison of two
already-existing hypotheses, not a new threshold sweep. Use the recorded
transaction-lane entry ledger, without adding an execution-volume threshold.
Run 15 is excluded because its capture is incomplete.

The replay implementation is in scripts/sniper_multibuyer_curve_replay.py and
the workflow downloads the original Run 16 and Run 17 artifacts. It must
report candidates, filled entries, no-fills, closed/open positions, net P&L,
profit factor, drawdown, and path/coverage failures. If the multi-buyer lane
also fails this exact execution replay, stop promoting sniper entry strategies
from the existing captures; do not launch another round of retrospective
threshold experiments.

## Work boundary

1. Import and normalize existing artifacts; do not start another collection
   run for this research phase.
2. Reproduce original ledgers and reports where the original inputs permit.
3. Complete the one paired exact-curve replay above; do not repeat broad
   threshold sweeps.
4. Implement one strategy state machine and one offline execution path only
   if the replay identifies a defensible candidate.
5. Preserve the original lanes as benchmarks only. No live transaction
   signing or submission.
6. Do not merge to main without explicit approval.

## Final decision today

- **Drop:** first-buy-only entry as an active strategy.
- **Retain as features:** multi-buyer breadth, positive net flow, no creator
  selling, reserve depth and early price-extension risk.
- **Do not promote:** current three-transaction high-conviction candidate;
  exact curve replay failed on the two complete sessions.
- **Build:** one unified, paper-only sniper whose entry is gated by later
  follow-through and executable net-edge feasibility. Until a defensible
  follow-through condition is specified, it must observe and report rather
  than place simulated entries.
