# Storage boundaries

QuoteMem-team opens an explicit, private workspace through QuoteMem 0.3.3's
`open_runtime`, which supplies the pinned HeavenBase SQLite backend. The
Team service uses that backend for all normal data access. Its schema extends
the workspace for Team receipts, membership, positions, tasks, memory
revisions, evidence references and context checks. Team publication writes
the version, current pointer, lexical postings, change event and idempotency
receipt in one backend transaction. A task contribution uses the same backend
transaction. There is no cross-service dual write for a Team publication.

The exact Team schema is a storage adapter. It does not make Team revisions
available through the upstream personal `/memory/*` routes or claim to run
them through QuoteMem's personal Add scheduler. Team's imports of pre-existing
personal evidence still use upstream provenance over HTTP. Imported evidence
withdrawal makes local copies unreadable before scheduling the separately
retryable upstream forget, as before.

A migrated legacy SQLite file remains an offline backup. The migration copies
a committed snapshot to the new canonical database, runs schema and integrity
checks and publishes the destination as a directory. The service opens that new
workspace only. See [deployment](deployment.md) for the cutover command.

## Scope and retrieval

Room membership is checked at the Team authority. Clients can request an
exact `room_id` when building a context, or search the partitions visible to
their active principal. A refresh keeps the selector from the context handle.
An audience change invalidates the old handle. The project scope binding can be
reproduced against QuoteMem's native Writer with the
[scope probe](../examples/probe_room_scope.py).

The lexical projection contains no text bodies or version history. Each
entry maps a token to a current revision in one partition. Head changes
update those entries in the same transaction. Reads seek postings by
workspace, scope, owner and token, then recheck selected heads, evidence
availability and transitive dependencies before returning content. A match
in another Room does not become a candidate. A broad query with common terms
can still visit many matching postings. The projection can be rebuilt from
committed heads.

## Local scale check

`python -m examples.benchmark_room_index` seeded one selective Chinese/English
match and additional unrelated memories in the target Room, plus a matching
item in another Room. It verified a primary-key seek on postings.
The recorded macOS run used QuoteMem 0.3.3 and 100 samples per size.
Times below start after opening the database transaction. The withdrawal
time runs from the withdrawal commit through the next transaction's refresh.

| Room memories | Recall P95 (ms) | Unchanged refresh P95 (ms) | Candidates examined | Withdrawal to refreshed context (ms) |
| ---: | ---: | ---: | ---: | ---: |
| 1,000 | 0.568 | 0.569 | 1 | 1.011 |
| 10,000 | 0.466 | 0.451 | 1 | 1.139 |
| 50,000 | 0.452 | 0.480 | 1 | 1.040 |

For comparison, a join plan that let SQLite start with the Room's memory
heads took 44.793 ms at 50,000 memories despite there being only one candidate.
The deployed query explicitly starts with the indexed candidates.

This benchmark measures the authority, not network, provider latency, or
polling frequency in individual harnesses.
