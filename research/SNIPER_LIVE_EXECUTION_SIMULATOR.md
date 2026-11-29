# Forward live-event paper execution simulator

This is an execution-mechanics module, not a profitable strategy or live trading system.

## Safety
- Paper-only: no transaction builder, signer, private key, RPC submission or wallet access.
- Signals must be independently produced by strategy adapters and frozen before an observation.
- A fill is a virtual fill against a later observed reserve state. It is not proof of chain inclusion.
- Latency and order expiry are explicit; events outside the window do not fill.
- Fee fields are event-derived when present. Gas is configurable.
- Market reserve inputs must be normalized and verified; SOL reserve fields are preferred.
- This initial model is a research approximation: virtual reserve quote math, no priority queue position,
  mempool/Jito competition, state races, blockhash expiry, validator rejection, or partial fills.
  Subsequent work must add measured failure/retry calibration and connect the live event feed.

## Intent and event schema
Intents: lane, mint, side (buy/sell), created_ms, delay_ms, amount_quote and expiry.
Market events: mint, quote_reserves, token_reserves, fee_bps, creator_fee_bps.
Use milliseconds consistently. Feed sequence/slot/signature should be captured by the adapter.

## Validation
Run `pytest -q`. Unit tests verify delayed eligibility, mint matching, buy/sell lifecycle and expiry.
