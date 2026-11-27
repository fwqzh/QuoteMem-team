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

## Authority and projections

Keep the event ledger, authorization state, and all current pointers in
SQLite. Each authoritative write changes its state and event in the same
transaction. QuoteMem and QuoteMem-team keep separate stores and migrations.
For upstream forgetting, the team service hides its local copies before
requesting the upstream change.

HeavenBase is reserved for data that can be rebuilt from committed SQLite
state and events. The candidates are a search index, an artifact directory
keyed by name, task and dependencies, and materialized context results keyed
by authorization domain and complete selector.

Any projection must report its covered sequence. Use it only when its coverage
matches the authoritative read snapshot. If it is behind, unavailable, or
cannot prove equivalence, run the full SQLite query. Partition candidates by
authorization domain and enforce the current SQLite authorization before
returning any result. A projection must support discard and rebuild while
SQLite continues to serve requests.

Defer HeavenBase during the room and publication work. Reconsider when the
full `select` p50 exceeds 20 ms on a representative workspace or when vector
retrieval is explicitly in scope. The first projection to evaluate is the
search index, with full SQLite selection as its same-snapshot oracle.

Sources: [QuoteMem storage](https://github.com/edsml-jz2321/QuoteMem#where-it-is-kept),
[QuoteMem's explicit HeavenBase bootstrap](https://github.com/edsml-jz2321/QuoteMem/blob/0c9c25031ab21360b38fe6e0417bcf1f580e96d9/src/quotemem/store/hb_runtime.py),
[HeavenBase workspace model](https://pypi.org/project/heavenbase/).
