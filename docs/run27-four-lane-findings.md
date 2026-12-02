# Run 27: four-lane sniper findings

Source: GitHub Actions run 46882242576, paper-only artifact. SOL/USD snapshot: $72.455 in the processed-feed replay artifact.

## What the run established

- The confirmed/recovered observer evaluated only 48 transaction summaries out of 7,781 captured summaries. Its decisions were therefore not representative of every timely processed-feed opportunity.
- The artifact preserved original processed-websocket receive times. The freshness audit found 598 transaction signatures with a recorded source-feed age within three seconds; 4,746 were stale and 2,437 lacked a usable processed-feed timestamp.
- The causal processed-feed replay evaluated all 598 fresh signatures. Within the shared 30-second launch window there were 432 transaction summaries across 22 mints. Lane A produced three raw rolling-flow signals; portfolio occupancy and its per-mint cooldown reduced these to two closed trades (one win, one loss), net approximately +$0.1257 after virtual execution costs.
- B and D had zero summaries meeting their same-transaction requirement of at least two buyers, at least 0.5 SOL of buys and positive net flow. Lane C had zero timely one-buyer seed summaries meeting its 0.5 SOL seed threshold, so it never reached confirmation. The no-entry result is therefore explained by unmet strategy gates, not by an adapter crash.
- The two Lane A trades realized approximately -0.002746 SOL and +0.004482 SOL, net +0.001735 SOL / +$0.1257 at the pinned replay SOL/USD rate. The first executable take-profit decision filled about 765 ms later at a loss; the second stop-loss decision filled about 2.5 seconds later at a gain. This is visible decision-to-fill price risk, not a guaranteed exit price.
- Two trades from one session are not evidence of a durable edge. The result is a diagnostic, not a profitability claim.

## Execution-model defect corrected

The original adapters triggered TP/SL from the ratio of spot marks. The virtual wallet actually sells tokens against bonding-curve reserves and deducts protocol fees and gas. A +20% spot mark therefore did not guarantee a profitable liquidation.

The adapters now:
1. retain the actual token quantity and quote cost from the virtual-wallet buy fill;
2. estimate liquidation proceeds from current virtual SOL/token reserves;
3. deduct the current protocol and creator fee schedule and the exit-side gas budget;
4. compare the resulting net liquidation return with TP/SL thresholds;
5. keep the existing time-cap exit as a fallback when reserve data is unavailable.

The actual sell still fills on a later eligible transaction, so the quote at decision time can differ from the eventual fill. That is execution risk, not a reason to backdate a fill.

## Strategy hypotheses from the research artifacts

| Hypothesis | Run-27 evidence | Status |
|---|---|---|
| Single-buyer seed followed by multi-buyer confirmation | execution_buy_0.5_sol: 2 trades, 1 win/1 loss, about +$0.0562 in the earlier mark-based ablation | Isolated in Lane C; corrected replay must validate it |
| Rolling positive net flow | 19 closed, 7 wins/12 losses, about +$0.0953, profit factor about 1.05 | Near breakeven; needs independent sessions |
| Moderate sell acceleration / absorption | Q3: 10 observations, 70% positive, median forward return about +7.61%, 50% above estimated cost hurdle | Small-sample research candidate |
| Moderate buy acceleration | Q3: 13 observations, 61.5% positive, median about +0.88% | Small-sample research candidate |
| Very high buyer breadth | Highest distinct-buyer bucket: median about -8.18%, only 11.1% above cost hurdle | Do not assume more buyers means a better entry |

The estimated gross execution-cost hurdle in the microstructure report was approximately 8.68%. The quartile findings are exploratory and subject to multiple-comparison bias; they are not ready for production rules.

## Why the original GitHub Action failed

The failed run was on an older recovery implementation. Feed telemetry recorded 90 websocket disconnects and 49 cross-provider payload conflicts. Six reconnect gaps were scheduled for automatic slot reconciliation; one gap spanned 11,265 slots. That gap flooded the confirmed-recovery queue and left 10,446 slots unresolved at shutdown, with 8,192 pending and 2,260 deferred.

The current main recovery implementation already caps automatic gap reconciliation at 1,000 slots and uses a longer drain window. Large gaps are now recorded as nonblocking audit gaps instead of being expanded into thousands of queued block fetches.

The follow-up quality-gate change separates the two responsibilities:
- The processed-websocket paper path must have dispatch records, stay within source and processing freshness limits, and finish without observer errors or poisoning.
- Incomplete canonical recovery remains visible as GitHub Actions warnings because it affects historical audit completeness, but it no longer falsely reports that the independent fast paper path failed.

The fast path now journals each eligible processed websocket payload, its source receive time, actual decision time, and eligible launch set in sniper_processed_events. Future replays prefer these exact payloads and fall back to canonical artifacts for older runs.

The feed deduplicator also fingerprints decoded Pump events rather than provider-specific raw log lines. An initially empty notification can be upgraded if another provider supplies decoded events; genuinely conflicting decoded payloads remain quarantined and are reported as warnings.

## Code changes in the candidate branch

- Four-lane paper decisions now consume fresh processed-websocket notifications immediately; canonical confirmed-block recovery continues independently for integrity, tape capture and research.
- The fast path uses the source-feed timestamp for freshness, the actual callback processing clock for order timing, a monotonic slot/receive guard, and fail-closed handling of stale or out-of-order events.
- The shared 30-second launch entry window is preserved.
- Lane C can stage a one-buyer seed (at least 0.5 SOL), but still requires a later-slot confirmation with at least two buyers, at least 0.5 SOL positive flow and at least 5% confirmation movement. Unconfirmed seeds expire on timer. Run 27 produced no timely seed candidates, so this remains experimental.
- The offline processed-feed replay is retained so future artifacts can compare the live fast-path dispatch with a reproducible counterfactual.

## Remaining validation

The corrected replay and full test suite must pass before merging. Even if run 27 remains positive, strategy performance must be checked across multiple independent sessions with exact curve quotes and realistic delayed fills. No real transaction submission is enabled.
