# Sniper execution-model audit and unresolved reserve gaps — 2026-11-28

## Purpose and scope

This audit continues from the merged event-driven executable-value simulator. It does not reopen the already completed entry-filter, buyer-count, volume-threshold, wallet-lock, exit-threshold, or broad latency experiments. No new observation sessions were collected and no live trading code was changed.

The work has four purposes:
1. Verify the chronology assumptions used by the one-wallet simulator.
2. Check how much execution delay is visible in the existing callback records.
3. Trace the two unresolved positions to their exact captured reserve discontinuities.
4. Fix a valuation edge case and add a targeted confirmed-block audit for those two slots.

## Existing simulation outcomes remain unchanged

The prior fixed model used a $10 wallet, $1 stake, one open position, 500 ms response delay, a three-second entry-order expiry, strict later-slot complete-transaction fill proxies, executable liquidation-value TP/SL checks, a 30-second time cap, observed fees and $0.0285 round-trip gas.

| Session | Candidates | Entries | Closed | W/L | Realized P&L |
|---|---:|---:|---:|---:|---:|
| Run 15 (incomplete) | 51 | 3 | 2 | 2/0 | +$0.534654 |
| Run 16 | 10 | 10 | 10 | 1/9 | -$0.373003 |
| Run 17 | 29 | 2 | 1 | 1/0 | +$1.153457 |
| Pooled closed trades | 90 | 15 | 13 | 4/9 | +$1.315108 |

Two open positions remain unresolved after reserve gaps. Their last valid liquidation quotes are stale diagnostic values, not current executable proceeds. They are not included in realized P&L or ending equity. Run 15 is incomplete, and the pooled result is not a single continuous wallet curve.

The Run 17 Anthropic winner (+$1.153457) dominates the positive pooled result. Excluding it, the other 12 closed trades sum to +$0.161651. Run 16 remains negative. No production promotion is justified.

## Chronology audit

The three original reprocessed transaction datasets were checked in observation-sequence order.

| Dataset | Transaction records with sequence and callback time | Duplicate sequence values across all mints | Duplicate sequence values among selected candidate mints | Callback-time regressions | Slot regressions |
|---|---:|---:|---:|---:|---:|
| Run 15 | 200,242 | 4 | 0 | 0 | 0 |
| Run 16 | 91,641 | 2 | 0 | 0 | 0 |
| Run 17 | 147,708 | 3 | 0 | 0 | 0 |

The duplicates across all mints do not occur within the selected candidate-mint streams used by the single-wallet simulator. The selected streams are monotonic in callback time and slot when ordered by observation sequence.

The simulator now enforces this property and stops instead of silently scheduling a candidate against inconsistent chronology.

## What the existing feed records say about delay

The candidate execution transaction records include `feed_latency_seconds`, calculated from the integer-second transaction timestamp and the local callback observation time. These values are approximate because the transaction timestamp is only second-resolution.

| Session | Candidate signals | Median feed latency | 90th percentile | Maximum |
|---|---:|---:|---:|---:|
| Run 15 | 51 | 0.877s | 1.226s | 1.366s |
| Run 16 | 10 | 0.969s | 1.154s | 1.303s |
| Run 17 | 29 | 0.958s | 1.348s | 2.381s |

The event simulator's selected later-slot entry-event delays, measured from the signal callback to the first eligible later-slot transaction callback, were:

| Session | Minimum | Median | Maximum |
|---|---:|---:|---:|
| Run 15 | 0.504s | 0.973s | 1.539s |
| Run 16 | 0.553s | 0.666s | 1.064s |
| Run 17 | 0.568s | 0.833s | 1.099s |

These are not measured wallet submission or transaction-inclusion latencies. They show that the 500 ms minimum delay often becomes a longer wait for an observed later-slot event. They do not prove that a signed transaction would have landed at that event or at its position in the block.

## Exact unresolved gaps

### Run 15 — FROG

- Mint: `9VfNW5e5uSFU1arqptzQAi9BHJknAFFB8ZTihDHBpump`
- Slot: `474668102`
- Previous captured transaction: observation sequence `45175`, signature `ZjF3fZk6vDVoeZNTLn5G6TAnTy2csJg8ouQPYT2kS2eqsxcLX4SkD6ECA9YnDJsMhcmeBeeQx1ntquNt7QWDAtZ`
- Next captured transaction: observation sequence `45176`, signature `FRxAcnQzNbEMVNoZBtBFVT2n1sJa7Ef7vSq4vZFXwGQPTEQgY9h6TtujqHdwFsSUVtkquYrHwqcNsMF8hgVifWK`
- Previous transaction final virtual reserves: 36,867,474,293 lamports / 873,127,346,687,574 token raw.
- Next transaction first virtual reserves: 30,939,151,379 lamports / 1,040,429,312,929,744 token raw.
- Unexplained pre-transaction change: 5,928,322,914 lamports of virtual SOL reserve and 167,301,966,242,170 token raw.

The original callback tape has no block transaction indices for this slot. The previous canonical slot-order workflow did not fetch this slot: its scope was reserve-discontinuous windows from previously closed latency-lane trades, and it did not include this later event-driven open-position path. The FROG gap therefore still needs a targeted confirmed-block fetch.

### Run 17 — LEANSOL

- Mint: `83pohRaaQtTFzY9p1D6rYhmJnr5knE5MkLvZU1EUpump`
- Slot: `474986380`
- Previous captured transaction: observation sequence `114935`, signature `5FqtVpx6MmhNznPZjgg5EYogaqhQagoJBcmGhydaETsNcZaHzCmo3iRMNPcbJosVT68ZTXkwZRWvM218TwLrEKgu`
- Next captured transaction: observation sequence `114936`, signature `61SJaXiq59u2nBYV3XJ8TSZVDGRTDCQsQDG9PQ55U8NruakrgY6oiL7NozWgUb1kJn31yMxRmBVhiPsPh7FS89qf`
- Canonical block transaction indices: 139 and 142.
- Previous transaction final virtual reserves: 36,072,880,368 lamports / 892,360,124,456,237 token raw.
- Next transaction first virtual reserves: 30,820,878,527 lamports / 1,044,421,884,023,069 token raw.
- Unexplained pre-transaction change: 5,252,001,841 lamports of virtual SOL reserve and 152,061,759,566,832 token raw.

The prior reprocessing did fetch this confirmed slot. It decoded 13 target-mint Pump trade events across the selected mints in the block; the LEANSOL boundary events remain at transaction indices 139 and 142 in the reprocessed tape. The block contained 208 transactions overall, 10 without log messages, and no newly recovered target signatures. The previous report did not retain the per-index evidence needed to determine whether indices 140/141 touched this mint or had undecodable/missing logs. This audit adds that targeted detail rather than assuming the missing reserve change is a trade.

## New targeted audit

A read-only Helius confirmed-block audit is added for exactly these two slots. It records:
- Whether both observed boundary signatures exist in the confirmed block and their canonical indices.
- Every decoded Pump trade event for the target mint in canonical transaction order.
- Transactions whose static or address-table-loaded account keys mention the mint but which have no decoded target trade event.
- Transactions without logs between the boundary indices.
- Reserve continuity between every decoded target-mint event in the slot.

The audit does not invent missing trades or repair the curve path by interpolation. If confirmed block data still cannot account for the reserve transition, the affected position remains unvalued and unresolved.

The audit runs automatically after this research change is merged to `main`. Its output artifact will be linked here after the run completes.

## Simulator corrections

Two defensive corrections are included:

1. **Chronology validation.** The event simulator now rejects callback-time or slot regressions against `observation_sequence` in the selected candidate-mint timeline. The existing three datasets passed this check.
2. **Invalid mark handling.** The previous helper returned wallet cash alone if an open-position liquidation quote raised an error. That could silently treat an invalid position as having zero value. It now returns unavailable equity, marks the position's valuation path invalid, and excludes that point from the equity/drawdown curve rather than silently writing down the inventory.

Synthetic tests cover both behaviours and the targeted audit's missing-event detection.

## Candidate scheduling evidence

The candidate ledgers explain the one-wallet opportunity cost:

- Run 15: 3 entries; 45 later candidates skipped while the wallet was occupied; 2 entry attempts failed reserve-path validation; 1 entry expired without an eligible fill.
- Run 16: all 10 candidates entered and closed.
- Run 17: 2 entries; 23 later candidates skipped while the wallet was occupied; 4 entry attempts expired without an eligible fill.

This is not a new strategy finding or a reason to change the one-position rule. It documents the opportunity cost of the fixed one-wallet policy.

## Decisions

- Keep the entry rules, 1 SOL execution gate, $1 stake, TP/SL/time-cap values and one-position policy unchanged. No retuning or broad sweep is justified by this sample.
- Keep the strategy paper-only.
- Do not count FROG or LEANSOL as closed trades or treat their last valid quotes as current balances.
- Complete the targeted confirmed-block audit before changing the curve-path validator.
- For genuine live-entry realism, a future separate forward paper telemetry phase must timestamp decision, serialization, RPC send, RPC acknowledgement, signature status, confirmed slot and failure reason. Historical feed callbacks cannot substitute for those measurements. No signed transaction or real-money execution is part of this work.

## Code and workflow changes

- `pumpbot/sniper_event_sim.py`: chronology validation and invalid-mark handling.
- `pumpbot/sniper_reserve_gap_audit.py`: exact two-slot confirmed-block audit.
- `.github/workflows/sniper-reserve-gap-audit.yml`: automatically runs the targeted audit after merge.
- `tests/test_sniper_event_sim.py` and `tests/test_sniper_reserve_gap_audit.py`: regression tests.


## 16. Final confirmed event-CPI resolution and corrected replay (2026-11-28)

This section supersedes the unresolved-gap status recorded above. The underlying cause was incomplete event decoding, not a mismatch in confirmed transaction order between RPC providers.

### Root cause

Pump emits trade events through Anchor `emit_cpi!` inner instructions. Some successful transactions had more trade events in their confirmed inner instructions than were available through their transaction logs. Helius and the independent PublicNode RPC could therefore agree on transaction order and still expose incomplete log-only event rows.

The confirmed-block decoder now resolves static and address-table-loaded program IDs, decodes Pump event-CPI payloads, and uses their instruction order for the canonical tape. It falls back to logs only when a transaction has no recognized Pump event-CPI payload.

### Final audit outcome

- The original **19 candidate-entry reserve-gap paths** were reconstructed from identical Helius/PublicNode event-CPI sequences. All 19 paths became reserve-continuous.
- The final candidate-entry audit reports **zero remaining reserve-gap cases**.
- Five unique open-position boundary cases were independently checked and reconstructed continuously:
  - Run 15 FROG mint `9VfNW5e5uSFU1arqptzQAi9BHJknAFFB8ZTihDHBpump`, slot 474668102: 17 target events.
  - Run 15 FROG mint `G26dnSXYHeNe7av3csoddg2AHDAMeJ3rxbPjCj6npump`, slot 474668048: 18 target events.
  - Run 15 AI mint `Ds2pdoqNyrdfJjEdiz4RVdL2mgYouccFpucCqmVypump`, slot 474672587: 29 target events.
  - Run 17 FREEFALL mint `GMHegGzw1WZ5vyAsw3FFPoqB5iL3Gfy8vSmUfMxwpump`, slot 474991353: 61 target events.
  - Run 17 LEANSOL mint `83pohRaaQtTFzY9p1D6rYhmJnr5knE5MkLvZU1EUpump`, slot 474986380: 19 target events.
- Helius and PublicNode agreed on canonical transaction order and target event sequences for these boundaries.
- The final open-position-tail rebuild resolved the Run 15 AI invalid path. Run 15 now has 47 closed trades and no open position.
- Run 17 retains one OPIUMBIRD position with a valid curve path but no eligible stop-loss exit fill before capture end. Its last observed executable liquidation estimate is about $0.340874; this is not a realized exit.

### Corrected final replay

| Session | Closed trades | W/L | Net realized P&L | Profit factor |
|---|---:|---:|---:|---:|
| Run 15* | 47 | 36/11 | +$3.842970 | 2.010548 |
| Run 16 | 10 | 1/9 | -$0.373003 | 0.219849 |
| Run 17 | 14 | 5/9 | -$2.727459 | 0.404198 |

Across all three separate sessions: 71 closed trades, 42 wins / 29 losses, +$0.742508 net, PF 1.083816. Excluding incomplete Run 15, the two complete sessions total -$3.100462 across 24 closed trades, PF 0.386765.

*Run 15 is an incomplete source capture. Its positive result is not a full-session validation. Run 17's open OPIUMBIRD loss is not included in realized P&L because no exit fill occurred.

### Decision

The data reconstruction issue is resolved for the audited candidate and open-position paths. The strategy decision is still **not production-ready**: both complete sessions are negative, and the pooled positive result depends on the incomplete Run 15 capture. No live trading is justified.

Do not repeat previous threshold or feature sweeps. If work continues, investigate a genuinely different signal using existing data, then validate it through forward paper execution telemetry rather than another broad historical parameter grid.

Implementation and replay:
- [PR #69](https://github.com/teddyjeremy/pumpfun-scalper/pull/69)
- [Final corrected simulation workflow run 46184492413](https://github.com/teddyjeremy/pumpfun-scalper/actions/runs/46184492413)
