# Forward Observation Deployment Readiness

## Purpose and scope
This milestone describes readiness requirements for a passive, research-only event observer and offline dataset audit. It is not a trading system. It must not generate, route, or submit trade orders, sign transactions, or connect collected events to automated strategy execution.

## Deployment gate
The observer is not deployable as a sustained service until every item below is verified and documented.

- [ ] Source configuration, credentials and provider terms reviewed; secrets never logged or committed.
- [ ] Observer remains read-only and has no transaction submission, signing, or order-routing capability.
- [ ] Data persistence tested through process restart and interrupted writes.
- [ ] Session boundaries and unique session identifiers documented.
- [ ] Event schema version stored with session metadata.
- [ ] Audit run on each session dataset; raw input preserved unchanged.
- [ ] Integrity report and manifest saved alongside dataset.
- [ ] Disk usage limits, retention policy, and alerting defined.
- [ ] Reconnect and degraded-provider events recorded as observations, not completeness claims.
- [ ] Time source, clock drift and timestamp semantics documented.
- [ ] Shutdown behavior and partial-session recovery tested.
- [ ] No claims of complete market coverage unless independently established.
- [ ] CI and tests verified for the proposed release.

## Session manifest (recommended)
Each offline session archive should include:
- session identifier and start/end metadata
- schema and software version / source revision
- data file names, byte sizes and SHA-256 hashes
- audit summary and audit software version
- provider and observation metadata, without secrets
- explicit limitations and any interruption markers

## Acceptance test plan
1. Create a session with a small synthetic dataset.
2. Close and reopen the archive; confirm byte-for-byte preservation of raw records.
3. Verify manifest hashes and detect a deliberately modified file.
4. Verify audit reports duplicate and missing metadata without silently rewriting data.
5. Simulate an interruption and confirm the archive is marked incomplete rather than falsely finalized.
6. Verify credentials are excluded from reports, logs, and manifests.
7. Confirm the observer cannot invoke execution-related code paths.

## Deployment status
Current PRs #73–#77 provide preliminary simulator, event, and audit foundations, but do not establish a deployed observer. The workflow scaffold currently runs validation only. This checklist is a planning/acceptance artifact, not deployment authorization.
