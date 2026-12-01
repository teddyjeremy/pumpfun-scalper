# Sniper recovery latency: sparse program notifications

The live feed uses Solana `logsSubscribe(mentions=[Pump program])`. It reports
transactions that mention the Pump program, not every produced Solana slot.
Therefore a gap between two notification slots is normal and does not imply a
missed Pump transaction.

The previous recovery behavior enumerated every produced slot between every
pair of Pump notifications, then fetched each block. This converted ordinary
chain activity into a large historical RPC backlog and forced the chronological
dispatcher to wait behind unrelated blocks.

The recovery coordinator now:
- dispatches observed Pump slots in ascending slot order;
- does not backfill ordinary gaps between sparse Pump notifications;
- records each websocket endpoint's last observed slot;
- backfills only the interval between the last slot before an actual websocket
  reconnect and the first slot observed after reconnect;
- retains bounded range chunks, chronological barriers, and fail-closed handling
  for actual reconnect recovery failures.

This avoids treating unrelated Solana blocks as required Pump strategy input,
while preserving a bounded recovery path for websocket outages. Full transaction
capture and strategy fills remain paper-only and continue to use confirmed blocks.
