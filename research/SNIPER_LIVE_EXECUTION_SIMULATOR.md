

## Provenance schema for transaction recovery (research-only)

The recovery manifest validator in `pumpbot/sniper_recovery.py` accepts recovered records only when signature, slot, provider, retrieval timestamp, event index/type and payload are present. Optional chain-time and transaction-index fields remain explicit. Normalization labels records `delayed_recovery` and hard-codes `causal_eligible=false`: recovered events may support offline audits and reconstruction but must not be replayed as if they had been available to a forward strategy at the original time. This module does not fetch transactions, interact with wallets, submit transactions, or connect to strategy lanes.
