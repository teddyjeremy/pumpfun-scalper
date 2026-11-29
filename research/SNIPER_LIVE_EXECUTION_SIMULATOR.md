# Forward live-event paper execution simulator

This module is a paper-only reference execution model, not a profitable strategy or live trading system.

## Safety and limitations
- No transaction builder, signer, private key, wallet access, or RPC submission.
- Signals must be independently produced by strategy adapters and frozen before observation.
- Fills are virtual reserve-derived references at later eligible events; they are not guaranteed inclusion or executable prices.
- Delay and order expiration are explicit.
- Fees are modeled as event fee basis points; input-side buy fee and quote-side sell fee are approximations.
- Gas is configurable and applied once per side.
- Reserve math uses a constant-product approximation, not validated Pump protocol exact quote math.
- No priority queue, mempool/Jito competition, validator ordering, race, rejection, partial fill, RPC simulation, retries, or feed adapter yet.
- No performance claims from this module alone.

## Schema
Intent: lane, mint, side (buy/sell), created_ms, delay_ms, amount_quote, expiry.
Event: mint, quote_reserves/virtual_sol_reserves, token_reserves/virtual_token_reserves, fee_bps, creator_fee_bps.

## Tests
Tests cover delay eligibility, mint matching, lifecycle, accounting output, fee boundary and expiry.
