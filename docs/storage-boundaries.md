# Storage boundaries

QuoteMem already uses HeavenBase for its evidence and revision store. The team
service integrates through the QuoteMem HTTP contract, so evidence continues
to benefit from upstream provenance, history and forgetting. The team service
keeps its own authority for membership, work assignments, publication
receipts, and context validation.

We retain two useful HeavenBase patterns in the team store:

- A workspace has an explicit storage root and a persisted schema contract.
  Initialization recognizes the workspace database before upgrading, migrates
  legacy SQLite files transactionally, and rejects
  schemas newer than the running service. Transports use explicit store
  instances. Workspace authentication never depends on an ambient active
  workspace.
- Evidence, canonical work state, and read-side selection have distinct
  responsibilities. Tasks, revision heads, guards, event sequence, and
  idempotency receipts share a transaction. Read-side acceleration has a
  complete SQLite query as its correctness baseline.

An optional HeavenBase integration can be considered for a rebuilt search or
artifact-catalog projection. It would consume authorized committed events.
A candidate index must report the sequence it covers, cannot widen access,
and must fall back to authoritative selection when behind. An engine change
for the write path would additionally need to pass replay, rollback,
revocation, and same-snapshot conformance tests. The current service uses
SQLite for those contracts.

Sources: [QuoteMem storage](https://github.com/edsml-jz2321/QuoteMem#where-it-is-kept),
[QuoteMem's explicit HeavenBase bootstrap](https://github.com/edsml-jz2321/QuoteMem/blob/0c9c25031ab21360b38fe6e0417bcf1f580e96d9/src/quotemem/store/hb_runtime.py),
[HeavenBase workspace model](https://pypi.org/project/heavenbase/).
