# Sniper Research Data-Quality Review (2026-11-29)

## Scope
Retrospective offline research/data-validation quality review only. Not a trading-system readiness assessment or deployment instruction.

## Review status
- PR #77 audit: Python and research replay CI passed at reviewed commit.
- PR #78 documentation: Python tests passed; research replay run was not returned by the workflow wrapper.
- PR #79 synthetic archive tests: Python and research replay CI passed at reviewed commit.
- All were open and unmerged at review time.

## Findings: PR #77 audit
- Timestamp checks have type-validation gaps: Python bool is an int subtype, and some later comparisons do not exclude bool values.
- Duplicate identity is based on signature/event-index/event-type; conflicting payloads under the same identity are not separately flagged.
- Not every canonical envelope field or nested type is comprehensively validated.
- No complete ordering, transaction-index consistency, or schema-version checks.
- Counts and slot ranges are descriptive only. They do not prove completeness, correctness, causality, or provider reliability.

## Findings: PR #79 tests
- Partial-line test checks newline presence in literal byte strings, not a real archive parser or recovery implementation.
- Hash checks exercise fixture serialization/literal bytes rather than file-writing and reading behavior.
- JSONL round-trip is a simple fixture; corruption and truncation boundary cases in an actual storage implementation are not tested.

## Historical candidate shortlist (not predictive evidence)
- Multi-Buyer One-Position
- Multi-Buyer Cluster
- V2 30-second benchmark
- Multi-Buyer with retrospective wallet-loss guard overlay

These are historical research candidates only. Incomplete captures, differing windows, retrospective filters, and pooled runs do not establish live performance or profitability. Runs 15–17 should not be represented as a continuous portfolio.

## Duplicate-work prevention
Prior investigations already covered first-buy/multi-buyer cohorts, one-position scheduling, event completeness/recovery, transaction-aware flow and creator sells, selection/lookahead concerns, entry/exit replay assumptions, costs/impact, short-horizon thresholds, wallet guards, and parameter sweeps. Any new retrospective analysis should define a distinct unanswered question and dataset before testing.

## Conclusion
Existing tests pass but coverage is limited. Maintain an evidence ledger separating measured outcomes, incomplete captures, test primitives, assumptions, and unverified claims. No candidate is approved for real-world trading.
