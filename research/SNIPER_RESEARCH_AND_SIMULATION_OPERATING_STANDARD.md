# Sniper research and simulation operating standard

This project remains paper-only. A run is a market-data collection and strategy experiment, not proof of profitability.

## Every observation run

1. Discover launches for the configured 60-minute window.
2. Record every launch, including non-SOL quotes, rejected launches, and launches never entered.
3. Preserve each discovered coin's complete available tape through the ten-minute post-discovery tail. Explicitly report first-30-second cohort coverage per mint.
4. Retain canonical transaction order, signature, slot, event index, block time, receive time, source, reserves, amounts, fees, creator and trader addresses.
5. Record feed disconnects, reconnect gaps, stale events, duplicates, queue overflow, unresolved slots and recovery coverage. Missing data is never classified as zero activity.
6. Freeze each strategy's source revision, parameters, wallet constraints and execution model for the whole run.

## Required post-run analysis

Use the same launch cohort and canonical event sequence to compare every lane and candidate:

- winners, losers, rejected winners, missed launches, and launches that no strategy considered;
- signal time, order submission, eligible fill event, actual simulated fill, exit trigger and exit fill;
- gross and net P&L, win rate, profit factor, average win/loss, expectancy, drawdown, time in position, capital utilization and trade overlap;
- fees, creator/protocol fees, network cost, priority cost, curve price impact, latency, stale/expired/rejected orders and adverse price movement while pending;
- loss attribution: signal quality, wallet/creator behavior, late entry, curve impact, latency, exit delay, fee/cost burden, data gaps, or accounting error;
- repeated early-wallet cohorts and creator/funder relationships only where confirmed by transaction evidence.

## Execution realism

- Replay events causally in canonical slot/transaction/event order; never fill against an event that occurred before an order became eligible.
- Use reserve-derived curve quotes for the actual stake size, not spot price alone. Apply protocol/creator fees and gas/priority costs separately.
- Calibrate latency from measured receive-to-processing and order-to-next-eligible-event distributions. Test conservative delay quantiles, not one optimistic constant.
- Model order expiry, no-fill/reject, pending-order state, one-position capacity, balance constraints, and stale/missing exit marks.
- Report price impact and slippage separately: curve impact is the difference between spot and size-specific curve quote; execution slippage additionally includes delay and adverse reserve movement before the eligible fill.
- Never call a reserve-reference fill a guaranteed real-world fill. Where priority ordering, inclusion, or partial fills cannot be observed, state the limitation and apply conservative scenarios.

## Strategy lifecycle

- Keep a stable benchmark and freeze each run's candidate rules before observing outcomes.
- Replay all candidates on identical data and execution assumptions.
- Promote only candidates that improve net expectancy and risk-adjusted results after costs and survive out-of-sample/walk-forward validation.
- Merge lanes only when their signals, positions and outcomes are genuinely complementary; drop lanes that are dominated or redundant across multiple cohorts.
- Build dynamic rules from measured conditional evidence (for example early-wallet cohort quality, buy/sell flow, creator risk, reserve depth and measured latency/slippage). Rules must have explicit bounds and fallback behavior.
- Do not retune against the same run and then present that run as validation. A run may generate hypotheses; later untouched data validates them.
- Each run must end with a decision log: keep, change, merge, drop, or collect more evidence, with the exact metrics and sample size supporting it.

## Minimum definition of done for a run

A report is incomplete unless it includes all-launch coverage, first-30-second cohort, data-integrity coverage, four-lane and benchmark replay, realistic cost/slippage scenarios, loss attribution, missed-opportunity analysis, and an explicit next experiment. If coverage or accounting fails, label strategy results inconclusive rather than adjusting strategy thresholds.
