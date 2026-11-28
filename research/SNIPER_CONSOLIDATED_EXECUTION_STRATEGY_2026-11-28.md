# Consolidated Pump.fun Sniper Strategy — 2026-11-28

**Status:** fixed research candidate; exact curve-execution replay pending across Runs 15–17.  
**Scope:** sniper only. Legacy K/B scalper is excluded and unchanged.  
**Mode:** offline historical replay only; no transaction signing or live submission.

## Decision

Stop adding new feature families and stop sweeping thresholds. Carry one candidate into one consistent execution replay:

**High-conviction three-transaction entry + at least 1.0 SOL gross buy volume in the final execution transaction + one shared position + later-slot curve-quoted entry and exit.**

This is a candidate to falsify, not a strategy approved for live trading.

## Evidence behind the choice

The original first-non-creator-buy baseline is consistently poor. Run 16 lost $20.46 over 295 trades and Run 17 lost $28.48 over 371 trades. Run 15 also showed a negative baseline, and its observation workflow was marked failed/incomplete.

Broad multi-buyer shadow portfolios produced much larger positive mark-based results in Runs 15–17:

| Run | Multi-buyer one-position paper trades | Wins / losses | Mark-based P&L |
|---|---:|---:|---:|
| 15* | 112 | 96 / 16 | +$25.03 |
| 16 | 37 | 15 / 22 | +$1.40 |
| 17 | 96 | 74 / 22 | +$21.74 |

These results are not executable evidence. The wallet-guard audit found same-slot entries and exits in Run 16, and paired later-slot exact-curve replay did not remain positive across sessions. The broad multi-buyer cohort is retained as a useful signal hypothesis, not accepted as a tradable strategy.

The most useful cross-session comparison is the existing high-conviction execution-quality ablation. Its entry and exit rules were held constant while the final execution transaction's gross buy volume was filtered:

| Run | Existing execution gate | At least 1 SOL execution buys |
|---|---:|---:|
| 15* | +$8.2899 / 73 trades | +$5.9845 / 63 trades |
| 16 | -$0.3835 / 12 trades | -$0.2168 / 10 trades |
| 17 | -$1.7664 / 53 trades | +$3.7829 / 38 trades |

On the two complete observations (Runs 16–17), the unfiltered lane returned -$2.1499 over 65 trades; the 1 SOL gate returned +$3.5661 over 48 trades. Including incomplete Run 15, the 1 SOL gate totals +$9.5506 over 111 trades.

This is still a reserve-mark paper ablation, not exact curve execution. Run 15 is incomplete, Run 16's sample is small, and all results are one-position lane replays on their respective captured sessions. The result justifies testing this one fixed candidate with realistic fills; it does not justify more threshold tuning.

*Run 15's source observation workflow was marked unsuccessful/incomplete. Keep it as supporting sensitivity, not a fully complete independent session.*

## Fixed candidate rules

### Entry

1. SOL-quoted launch only; exclude unsupported cashback and completed/migrated curves from curve replay.
2. **Signal transaction:** at least two distinct non-creator buyers, positive net SOL flow, and no creator sell.
3. **Confirmation transaction:** a separate transaction within 3 seconds; at least two distinct buyers, at least 0.50 SOL gross buys, positive net flow, no creator sell, and at least +5% within-transaction price movement.
4. **Execution transaction:** a third separate transaction within 3 seconds of confirmation; at least one buyer and one buy, positive net flow, no creator sell, and **at least 1.0 SOL gross buy volume**.
5. One shared open position at a time. Keep the existing $1 fixed paper stake. Do not add wallet-loss cooldowns or other new filters.
6. The hypothetical buy is not placed inside the execution transaction. Wait 500ms from its observed callback, then select the first complete transaction in a strictly later slot and quote the buy after that transaction.

### Exit

- Take profit: +20%.
- Stop trigger: -12%.
- Maximum hold: 30 seconds.
- Evaluate the existing V2 exit trigger, then wait 500ms and require a complete transaction in a strictly later slot before the hypothetical sell.
- For timer exits, the timer itself is the trigger; a same-slot or pre-timer transaction cannot be used as the liquidation fill.
- A configured stop is not a guaranteed maximum loss. A gap through the threshold can produce a worse fill.
- If no eligible exit fill is observed before the capture ends, retain the position as open/unfilled; do not force a stale liquidation.

## Execution model

The new `high_conviction_1sol_execution` lane in the existing curve replay uses the existing V2 trade decisions, filtered on the recorded `entry_buy_sol >= 1.0`. It compares the optimistic immediate quote with the selected candidate's 500ms-response-delay plus next-later-slot fill model.

The curve replay:
- Quotes the $1 buy using Pump integer exact-quote-in arithmetic and observed protocol/creator fee rates.
- Replays intervening external buys and sells against counterfactual reserves.
- Quotes the full position sell using exact integer curve math and the exit transaction's observed fees.
- Includes the existing $0.0285 round-trip gas assumption.
- Does not add the old fixed 1.5% slippage on top of exact curve price impact.
- Validates reserve continuity, transaction atomicity and curve-completion/cashback exclusions.
- Uses canonical confirmed-block transaction order where reserve discontinuities require reconstruction.

This is materially closer to executable economics than reserve-mark P&L, but it is **not a confirmed chain fill**. We do not have actual signed submissions, leader inclusion, priority-fee bids, failed transaction outcomes, or token-account rent timing. The 500ms response delay is a stated model assumption, not a measured end-to-end transaction inclusion guarantee.

## What is dropped or frozen

- First non-creator buy as a standalone strategy: rejected.
- Broad independent per-mint shadow portfolios: not a deployable capital model.
- Same-slot multi-buyer headline gains: not accepted as executable.
- Wallet-loss locks and cooldowns: frozen; paired later-slot curve results did not establish a stable positive result across Runs 15–17.
- High-conviction V3's 25% TP / 10-second age restriction: not selected; its incremental effect was not consistently established.
- New buyer-count, HHI, flow-acceleration, sell-pressure, pullback, breakout, and early-timeout sweeps: stop. These families have already been explored and do not need another round.

## Required replay set

Run the same fixed candidate on existing captures only:

| Observation | Source Actions run | Artifact | Treatment |
|---|---:|---|---|
| Run 15 | 46055823769 | `pumpfun-launch-sniper-15` | Include, clearly flag incomplete capture |
| Run 16 | 46116613167 | `pumpfun-launch-sniper-16` | Complete observation |
| Run 17 | 46151642812 | `pumpfun-launch-sniper-17` | Complete observation; canonical-order fetch previously failed before the version-1 RPC fix |

No new observation run is required for this phase. Reprocess each existing artifact once with the merged replay code and compare the candidate's immediate and 500ms/later-slot curve results independently by session. Do not pool overlapping latency lanes or add their P&Ls.

## Promotion rule

Do not deploy based on the reserve-mark ablation. The candidate is rejected if its later-slot exact-curve results are negative or depend on a small number of exceptional winners, if too many paths cannot be reconstructed/quoted, or if the session split is materially unstable. A positive historical replay would justify a separate forward paper/shadow validation step, not immediate live trading.
