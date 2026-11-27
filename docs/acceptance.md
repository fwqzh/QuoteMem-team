# Implementation acceptance record

## Room iteration phase 0

- A migrated credential keeps its token and principal. The schema migration
  rolls back the member rename if a later statement fails.
- Two credentials for one principal can access the same context. Revoking one
  leaves the other active. Another workspace cannot revoke either credential.
- Unchanged validation checkpoints its read snapshot without incrementing the
  context generation. A full check still handles a burst of 129 unseen
  events. The following validate reuses the checkpoint. A write between the
  read and checkpoint is detected by the next validation.

Run `python3 -m examples.benchmark_validate_checkpoint --rounds 60` to
compare with the previous read-only behavior. A local run measured p50
of 0.795 ms after 129 unrelated events and 0.855 ms after 1,000 with a warm
checkpoint. The previous path took 1.665 ms and 5.717 ms respectively. The
measurements include SQLite reads and exclude HTTP transport.

## Room iteration phase 1

The room path has its own tested publication flow. Existing workspace members
are enrolled in the default team room at migration. Fresh workspaces add the
first principal as maintainer; subsequent room grants are explicit.

- Confirmed room snapshots enter member contexts. A principal outside the room
  sees no publication in context, reads, or history.
- Sharing a private version keeps a fixed snapshot when the author updates the
  private original. Room readers cannot retrieve that original.
- Sharing a publication owned by another author through its version reference
  returns `resale_denied`.
- Removing a member refreshes their existing context. Withdrawing a source
  publication clears dependent publications and leaves the private copy intact.
- Each evidence mode stores only the shareable fields. A declared reference
  can be published with no evidence copy on the workspace server.

- The v7 migration copies valid team heads and their dependency edges into
  the default room. Existing members retain access and a workspace admin who
  is outside the room cannot retrieve migrated content. A failed copy rolls
  back the migration, including its version and projection tables.
- A database created by the pre-Phase-0 commit `97236b0` migrated to the
  current schema. Both existing credentials retained access, SQLite reported
  no broken foreign keys, and withdrawing the migrated source removed its derived
  snapshot from recipient context while leaving the author's private original.
- `POST /memories` writes private records and rejects shared scope. Task and
  lesson lineage retains its legacy revision IDs. Legacy context handles
  expire at the upgrade boundary.
- The native room replay checks 2,200 patch results against full selection in
  the same snapshot, including 12 changes in room membership across two runs.
  It observed zero divergent results and zero unauthorized revisions.

## Room iteration phase 2

- The exact proposed version requires confirmation. A competing replacement
  with the same old head becomes stale after the first one is confirmed.
  Withdrawals clear the key without restoring earlier versions.
- Only the author can see whether the current private record has diverged
  from its publication. Room context keeps the immutable snapshot.
- Declared sources and verified QuoteMem imports carry persisted provenance.
  The verifier does not infer trust from a source label.
- Evidence withdrawals clear affected publication heads in the source
  transaction and propagate through publication dependencies across rooms.
  Context validation can skip unrelated evidence when it has a cutoff and
  can establish that the selected ancestry is unaffected. Unknown changes,
  missing cutoffs, and task-lineage sources still recheck selection.
- In the phase 2 run of the checkpoint benchmark, warmed p50 was 0.893–0.970 ms
  across 0, 129, and 1,000 unrelated events. The always-read path measured
  2.713 ms at 129 events and 11.116 ms at 1,000.

## Room iteration phase 3

- The request hook rebuilds when the latest user text changes, applies patches
  when it stays the same, and substitutes an unavailable marker on failure.
  Node tests verify the pending preview and the exact-version approval command.
- New shared task notes appear only when the matching task is requested.
  Task writes cannot enter the ordinary room context or supersede a migrated
  snapshot. The explicit publication workflow controls both operations.
- CI runs two isolated, interactive Pi v1.6.1 terminals with a scripted local
  model. Each connects through the launcher prompts with its own credential.
  The test exercises the native `memory_share` tool and verifies the exact version
  first appears in the recipient's model input after `/team-confirm`. The next
  request after withdrawal lacks that version and still includes an independent
  confirmed memory. A separate MCP process updates the independent memory
  between two requests, so the same run checks MCP and Pi interoperation.
- The launcher masks credentials and leaves the existing Pi model settings
  intact. Pi generates its own first-run defaults. A terminal regression test
  checks that echo is off when the prompt appears and is restored afterward.
- The phase 3 suite passed all 57 Python tests including the real process
  tests, two Node tests, and 2,200 room replay comparisons.
- A local benchmark ran the validation paths from the pre-Phase-0 commit
  `97236b0` and the Phase 3 service at `301a053` against equivalent fixtures.
  Every measured check returned `valid`. With 0, 129, and 1,000 unrelated events,
  the original p50 was 0.768, 1.744, and 5.498 ms. The Phase 3 warmed p50 was
  0.997, 0.948, and 0.975 ms. Each value is the median of 100 local checks
  without HTTP transport.
- Technical delivery uses the automated two-terminal gate. A
  [two-person usability trial](../README.md#connect-two-people) remains available
  for follow-up feedback on onboarding and real model behavior.

Run the terminal acceptance test with the same Pi executable locally.

```sh
PI_BIN="$(command -v pi)" python3 -m unittest discover -s tests -p test_pi_live.py -v
```

This record maps the design scenarios to the current implementation. It
reports local software conformance and distinguishes it from deployment and
model-behavior results.

| Trace | Verified behavior | Remaining coverage |
|---|---|---|
| T1 Selective sharing | Separate credentials and team, private, and named-role scopes. Evidence, memory, history and lesson feedback use the current audience. Derivation rejects broader publication. | Multiple roles per principal and per-object grants. |
| T2 Concurrent correction | Threaded same-revision CAS test and evidence/memory replay. A writer process exits after SQLite commits and before sending the HTTP response; replay returns the existing revision without a second event. | Machine or disk loss outside SQLite's local durability model. |
| T3 Supersession and restriction | History includes superseded authorized revisions. Restriction removes evidence, history and active context. | More fine-grained per-role evidence policies. |
| T4 New contender | Fresh and lower-ranked contenders, hidden documents, exact byte budget, refresh differentials, bilingual ranking and a required key that becomes available after a team publish. | Alternative ranking policies. |
| T5 Withdrawal cascade | Recursive local withdrawal plus real QuoteMem add, provenance, forget and reconciliation with local providers. A worker exits after upstream forget and before committing its local receipt. A second process waits for the lease to expire and recognizes the already forgotten source. | Concurrent lease rollover with a still-running worker. |
| T6 Read boundaries | SQLite transaction snapshot, context expiration, journal-compaction fallback and full revalidation after a ranking upgrade. A role change requires a new context. | External projection epochs and configurable selection policies. |
| T7 Runtime interoperability | A separate stdio MCP writer changes shared state between two real Pi model requests. Pi receives exactly one current block. Stale generation rejection and adapter failure behavior are covered. | Real validation of other optional host adapters. |
| T8 Top-K replacement | Exact cutoff reuse for later insertions and full selection fallback after a selected item is removed. | Retained candidate-buffer refill and exhaustion proof in the service. |
| T9 Guarded writes | Completed prerequisites and absence of unfinished visible tasks with specified labels are checked inside task commit. Tests cover a blocker committed before a contribution, a new task created afterward, and a hidden blocker. | Custom registered predicates and other aggregate types. |
| T10 Restrict then replace | A snapshot opened before role loss sees only old content even after newer content commits. Fresh calls enforce the current role and refuse disabled credentials. Rotation preserves the principal's private state. | Policies with multiple role assignments or per-object grants. |
| T11 Shared workspace | Independent clients exchange task and artifact versions. A local Caddy process accepts separately credentialed clients over verified TLS, including a separate MCP process. | Separate physical machines and external artifact resolution drill. |
| T12 Task reassignment | Generation and expiring assignment lease fence stale contributions before and after takeover. Missing or corrupted local input or output bytes prevent attestation. | Automated revocation after external object loss. |
| T13 Independent contributions | Separate tasks commit concurrently without rejecting an unrelated update. In a paired replay, dependency-aware commit accepts both and a workspace-clock control accepts one. | Timing comparison under concurrent agent workloads. |
| T14 Combined conflict | Both report/data commit orders prevent a stale report. A write-key-only control exposes the stale report in both orders. A batch that invalidates one of its own memories rolls back. Explicit retirement clears dependent heads and affected task memories. | Verified multi-artifact replacement as one composite operation. |
| T15 Lost reply | Contribution replay deduplicates by operation ID; failed writes roll back. An HTTP memory write is replayed across a forced process exit. | External artifact orphan cleanup and machine loss. |
| T16 Proposal adoption | One task per proposal and authorization over source and replay. An MCP process discovers shared tasks; the HTTP path filters restricted and foreign tasks before pagination and supports claiming a visible result. | Product workflow with more hosts and roles. |
| T17 Reusable lessons | Lesson applicability and limitations appear in context. A second task records feedback for the exact old revision. After the lesson is updated, the context changes while feedback remains versioned and access-controlled. | Broader evaluation of whether consumers correctly apply applicability criteria. |
| T18 Receipt after restriction | Replays reauthorize task, source, exact memory revision, proposal and feedback. Role loss denies replay of a contribution containing a restricted memory. | Partial replay of visible fields and retention testing. |
| T19 Verification reuse | Unrelated change preserves exact receipt. Request or rule change requires revalidation. A Unix operator CLI hashes real input and output files. Retiring an input after issuance invalidates the contribution. | External CI attestation. |

## Reproduce

```sh
python3 -m unittest discover -s tests -v
node --test adapters/pi/test.mjs
python3 -m examples.two_agents
python3 -m examples.compare_contributions
python3 -m examples.replay_validation --seed 742
python3 -m examples.replay_validation --seed 3619
python3 -m examples.benchmark_validation --records 1000 --rounds 30
```

To exercise both installed processes, set `PI_BIN` and `QUOTEMEM_LIVE_BIN` to
their executables and run the same Python suite. Both tests use temporary
state and local scripted providers. The benchmark measures the ranking fast
path in a sparse-write workload. It is not a claim about general harness
latency or large deployments.

## Mixed-write replay

Two fixed-seed runs compare the applied patch with full selection on the same
SQLite snapshot for five views. The trajectories include private and team
publishes, restriction, withdrawal, a previously missing required key,
UTF-8 budget boundaries, journal compaction and 132-event bursts.

| Metric | Seed 742 | Seed 3619 |
|---|---:|---:|
| Checks | 1,100 | 1,100 |
| Freshness misses among changed results | 0 / 60 | 0 / 60 |
| Refresh signals among unchanged results | 0 / 1,040 | 0 / 1,040 |
| Unauthorized output among reads with forbidden revisions | 0 / 1,059 | 0 / 1,033 |
| Patch outputs differing from full selection | 0 | 0 |
| Full selections with workspace-watermark invalidation | 1,075 | 1,075 |
| Full selections with dependency-aware refresh | 174 | 169 |

These counts cover the deterministic storage workload. The baseline reruns
selection when the workspace watermark changes. Separate HTTP tests cover
independent credentials and task-scoped views.

## Sparse-write scale check

The same one-context, 30-round workload was run at three sizes on a local
arm64 Mac. Every write adds a lower-ranked candidate and the view already
contains its five allowed items.

| Initial memories | Median refresh | Median full selection |
|---:|---:|---:|
| 1,000 | 0.418 ms | 6.894 ms |
| 10,000 | 0.415 ms | 65.721 ms |
| 50,000 | 0.383 ms | 372.374 ms |

Run `python3 -m examples.benchmark_validation --records 50000 --rounds 30`
to reproduce the largest point. Both paths run in the same process and
transaction per round. These timings measure the cutoff optimization and
full selection in this workload.

## Publication controls

The replay starts both writers from the same workspace state. It compares
actual commits with a policy that rejects stale workspace clocks and a
simulation that checks only written heads and omits the report's declared read
dependency. The two last columns count cases that publish a report based on a
superseded dataset.

| Commit policy | Independent commits accepted | Report first with stale report | Dataset first with stale report |
|---|---:|---:|---:|
| Declared dependencies | 2 / 2 | 0 / 1 | 0 / 1 |
| Entire workspace clock | 1 / 2 | 0 / 1 | 0 / 1 |
| Write-key-only control | 2 / 2 | 1 / 1 | 1 / 1 |

The dependency-aware path rejects the dataset write when the existing report
would become inconsistent. If the dataset commits first, it rejects the report
whose declared input has changed.
