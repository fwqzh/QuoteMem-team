# QuoteMem-team

QuoteMem-team is a shared memory base for people and their agents. Each person
chooses which decisions and observations to publish to a room. A publication
contains an approved snapshot, and the private original can stay on the
author's device. Members' agents retrieve the room's confirmed versions and
refresh their context when a decision changes or a source is withdrawn.

## Run the demo

Requires Python 3.11 or later. Run from the repository root:

```sh
python3 -m examples.two_agents
```

The demo starts an ephemeral server and exercises a two-person room. It shows
approval, context refresh and cascading withdrawal, with the original private
memory still available to its owner.

## Connect two people

Install the service with `python3 -m pip install .`. The operator can prepare
a fresh workspace with separate credentials for both people:

```sh
TEAM_DB="$PWD/team.sqlite3"
quotemem-team --db "$TEAM_DB" member demo alice
quotemem-team --db "$TEAM_DB" member demo bob
quotemem-team --db "$TEAM_DB" room-list demo alice
quotemem-team --db "$TEAM_DB" room-member demo alice TEAM_ROOM_ID bob member
quotemem-team --db "$TEAM_DB" serve
```

Use the room ID printed by `room-list`. Share the endpoint, workspace name and
individual credentials with the participants using your usual secret transfer.
For agents on other machines, publish the loopback service through HTTPS.
[Deployment and device credentials](docs/deployment.md)

Both participants can open their existing Pi installation from this checkout:

```sh
./adapters/pi/connect.sh
```

The launcher prompts for the service URL, workspace name and individual device
credential without echoing it. It loads the extension for this session through
environment variables. Pi may initialize its own defaults on first run. You can
complete the connection without editing any configuration files.

1. Alice asks Pi to share a decision in the team room, using a phrase she has
   kept private as the verification marker.
2. Bob asks Pi what the team decided, without providing the marker. Before
   confirmation, the proposed decision is absent from Bob's room context.
3. Alice checks the pending text and runs `/team-confirm VERSION_ID`. Bob
   repeats the same question and checks that the confirmed marker now appears.

For a two-person usability trial, record the branch, the two principal aliases
and whether steps 2 and 3 passed. Keep the device credentials and any private
notes out of the report. The same flow is exercised in CI with two interactive
Pi terminals and a local scripted model. [Technical acceptance](docs/acceptance.md#room-iteration-phase-3)

## Host compatibility

| Host | Read room memory | Share and confirm |
|---|---|---|
| Pi | Refreshes its context on each model request from the latest user text | Native `memory_share` tool and `/team-confirm` |
| Codex | Explicit context tools through the stdio MCP bridge | Explicit `memory_share` and `memory_confirm` calls through MCP |
| Other MCP hosts | The same explicit bridge tools | The same explicit share and confirm |
| HTTP clients | Context build, validate and refresh | Publication API |

Python clients can import `WorkspaceClient` and `apply_context_patch` from
`quotemem_team.client`. The demo uses both over the same HTTP API available to
MCP and other hosts.

## HTTP API

Send `Authorization: Bearer <member-token>` and JSON to
`/v1/workspaces/{workspace}`. All data endpoints below use POST.

| Path | Request and behavior |
|---|---|
| `/identity` | Empty JSON object. Returns the authenticated workspace, principal and role. |
| `/evidence` | `scope`, `source` and `quote`. Creates a source binding. |
| `/memories` | Writes a private memory from `key`, `assertion`, an owned `evidence_id`, and optional `depends_on` revision IDs. Replace a version using `expected_revision_id`. |
| `/rooms/list` | Lists rooms the caller belongs to. |
| `/publications` | Propose a room snapshot using `room_id`, `key`, and either an explicit assertion or an owned `source_revision_id`. Use `expected_version_id` to replace the current head. |
| `/publications/versions/{id}/confirm` | Confirm this exact proposal as its author or as a room maintainer. |
| `/publications/{id}/read`, `/publications/{id}/history` | Read currently authorized versions. |
| `/publications/{id}/withdraw` | Withdraw the selected version and its derived publications. |
| `/contexts` | `query`, optional `max_items`, `budget_bytes`, `required_keys` and `ttl_seconds`. Required keys resolve the default team's confirmed publications and preserve an unavailable slot when absent. Returns items and a context generation. The budget covers the canonical JSON items array. |
| `/contexts/{id}/validate` | `generation`. Reports whether recomputing the same authorized view changes its output. |
| `/contexts/{id}/refresh` | `generation`. Returns `base_generation`, new `generation`, `remove`, `upsert` and `order`. Apply removals and upserts by revision ID, then use the returned order. If the base generation is stale, rebuild the context. |
| `/evidence/{id}/read` | Empty JSON object. The evidence owner can read the original source binding. Room members read the cropped snapshot through its publication. |
| `/evidence/{id}/restrict` | Empty JSON object. The owner or a team administrator can restrict previously shared evidence to its owner. Dependent assertions then stop appearing in current and historical reads. |
| `/memories/{id}/history` | Empty JSON object. Returns up to 100 readable versions, newest first. Superseded versions remain readable while their sources are authorized. |
| `/evidence/{id}/withdraw` | Empty JSON object. The owner or a team administrator can make an eligible source unavailable. |

Room membership controls shared reading. A publication defaults to
`reference`, which copies the source label. Choose `quote` to include a quote
or an exact `excerpt`, or choose `attestation` to omit source and quote. An
explicit `source` lets you share a declared reference without sending the
private original to the workspace. Confirmation puts the version in member
contexts. Each version remains a snapshot if the author edits the private memory.
Only its author can see `private_diverged` when reading a publication bound to
a private revision. Source withdrawal invalidates dependent publications.

Each request derives the workspace, principal and role from the registered
credential. If the role changes, rebuild existing contexts on HTTP 410
`context_role_changed`. An optional `Idempotency-Key` deduplicates retries of
the exact request. Replayed receipts are checked against current access.

## Import a QuoteMem quote

A local administrator can import an exact readable revision from a managed QuoteMem
service. Set `QUOTEMEM_TOKEN` in the operator's shell and run:

```sh
python3 -m quotemem_team import-quote demo alice USER_ID MEMORY_ID REVISION_ID
```

The command verifies the returned revision and UTF-8 byte span before creating
an evidence binding. It returns an evidence ID for publishing a memory. Reading
that binding returns verified QuoteMem provenance, including the memory and
revision identifiers and quote index. Directly registered evidence is marked
`declared`. Imported
evidence defaults to private. Use `--scope team` for evidence approved for the
receiving workspace. The importer copies the quote into SQLite.
Managed full-memory withdrawals hide local copies immediately and are
retriable upstream. Use reconciliation to detect upstream changes.

## Implementation status

The service uses deterministic lexical ranking with Unicode normalization and
Han-character matching for Chinese and mixed-language queries. It recomputes
context from one snapshot when a relevant event arrives. A recorded event
watermark lets it skip selection for unchanged views and views affected only by
inaccessible or unrelated writes. A ranking migration clears old check
watermarks so existing handles are fully reselected before reuse.
Shared current versions use compare-and-swap. Evidence withdrawal or replacement
of a prerequisite invalidates dependent revisions recursively. It does not recall
data a client already received. The client is responsible for replacing its
managed prompt block. Pi replaces that block before each model request.
The managed upstream withdrawal queue and reconciliation commands are described below.

Run the test suite with:

```sh
python3 -m unittest discover -s tests -v
```

## Workspace contributions

Workspace members can create a task with `POST /tasks` and a `title`. Discover
open tasks using `POST /tasks/list` or the `task_list` MCP tool. Pass `state`
to filter by `open`, `active`, `done`, `needs_review` or `all`. Pages use
UUID order and current visibility. Pass `next_after` as `after` and keep the
same filters while paginating. Set `labels` on task creation and filter by one
exact `label`. Read one task with
`POST /tasks/{id}/read`. Claim an open task with
`POST /tasks/{id}/claim` and its `expected_generation`. An administrator can
reassign an active task using the same route and an explicit `assignee`.
Pass `lease_seconds` (1–3,600) on claim to let another member take over after
expiry. The current assignee can renew an unexpired lease via
`POST /tasks/{id}/renew` with its current generation and `lease_seconds`.
Completion checks the lease and generation inside the transaction. A claim
without a lease remains assigned until completion or explicit reassignment.

The assigned member can submit `POST /tasks/{id}/contribute` with:

```json
{
  "expected_generation": 2,
  "artifacts": [
    {
      "name": "report",
      "locator": "urn:sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    }
  ],
  "memories": [],
  "complete": true
}
```

A contribution atomically stores artifact revisions, publishes any supplied
memories using the existing memory request shape, and advances the task
generation. Use an `Idempotency-Key` to retry after a lost response. Artifact
replacements require the expected head revision. Optional `requires_artifacts`
entries name a task ID, artifact name and required revision. The service rejects
a change that would leave any currently published artifact pointing to a
different dependency head. The external artifact store retains the bytes.
Workspaces can require a verification receipt before accepting artifact
pointers.

List heads with `POST /tasks/{id}/artifacts`, or include `task_id` when building
a context to make the task summary and its artifact heads mandatory items.
Task and artifact records currently use workspace-wide visibility.

## MCP client

Start the HTTP service, then configure the host to launch the stdio bridge
with a separate member credential per Agent:

```sh
TEAM_WORKSPACE=demo TEAM_TOKEN="$ALICE_TOKEN" python3 -m quotemem_team.mcp
```

Set `TEAM_URL` to a custom loopback HTTP or HTTPS endpoint as needed. Set
`TEAM_CA_FILE` to a PEM certificate bundle if the site uses a private CA. The bridge
uses the same workspace API. Use `room_list`, then `memory_share` to propose
a snapshot. Use `memory_confirm` for the approved version ID. Set an
`operation_id` for retryable writes. Other explicit tools cover private
memory, context, and the workspace task APIs. The bridge leaves model prompt
assembly to the host.

## Validation benchmark

Run `python3 -m examples.replay_validation` for 1,100 mixed-write checks
against full selection and a workspace-watermark comparison. See the
[acceptance record](docs/acceptance.md) for the measured counts.
Run `python3 -m examples.compare_contributions` to compare two independent
writes and the two commit orders for a report with a versioned input.

Run `python3 -m examples.benchmark_validation` from the repository root. It checks
the refreshed result against full selection after each legacy task-style write. This workload
measures the safe fast path for lower-ranking inserts after a count-limited view
fills. Selected-item changes, dependency changes, and uncertain event ranges
still use full selection. The measurements cover local storage code, not
end-to-end harness latency.

## Pi request-time context

Pi sends the latest user text to the workspace service as a lookup query.
The service retains the context selector until its context record is pruned.
The extension replaces its managed block for each model request. When the
query changes it rebuilds the context. On connection failure it marks shared
memory as temporarily unavailable and drops the old block contents.

The pending summary is held in the current Pi session for confirmation. Set
`TEAM_TASK_ID` to include one task, its notes and its artifact references. Run
`node --test adapters/pi/test.mjs` and set `PI_BIN=/path/to/pi` when running
the Python suite to test with Pi 1.6.1 and a local scripted model.

## Problem proposals and task prerequisites

Members can submit `POST /proposals` with a `title` and a team-visible
`evidence_id`. An administrator can adopt that proposal using
`POST /proposals/{id}/adopt`. Repeated adoption returns the same task.
Restricting or withdrawing the source hides tasks derived from that proposal.

Pass `requires_tasks` when creating a task to require other workspace tasks to
be done before accepting `complete: true`. The completion condition is
rechecked inside the contribution transaction.

A contribution can also set `no_unfinished_tasks_with_labels` to require that
no other visible task with any listed label is unfinished at commit. The test
includes newly created tasks and only uses tasks visible to the submitter.
The condition applies at commit time. A later task can use the same label.

## Reconcile copied QuoteMem evidence and maintain the journal

After rejecting a source locally or changing it in QuoteMem, run
`python3 -m quotemem_team reconcile-quotes demo` using the same upstream URL
and a token scoped to that service. The command withdraws copied evidence
when QuoteMem definitively removes or changes it. Transient errors are counted
and return a nonzero exit status. In managed deployments, use local withdrawal
before upstream revocation so clients never depend on the reconciliation interval.
The command only reads upstream data.

Run `python3 -m quotemem_team compact-events demo --keep 10000` to bound the
event journal. Contexts whose validation watermark precedes the retained
history fall back to full selection. New context handles expire after 24 hours
by default. Clients rebuild on HTTP 410. Use `quotemem-team prune-contexts`
to remove expired handles and their temporary validation state.

Set `QUOTEMEM_LIVE_BIN=/path/to/quotemem` to run the live upstream contract test.
It starts the real executable with a temporary database and local scripted
providers, checks add, provenance, import and upstream forget, then verifies
that reconciliation removes the old team context. It uses no cloud API key.

### Verified artifact publication

A workspace administrator can set a verification rule using
`POST /rules/verification` with a `label` and, when replacing a rule, the
`expected_version`. Once enabled, an artifact contribution needs a receipt
issued by a trusted administrator after it verifies the proposed inputs.
Call `POST /tasks/{id}/verify` with the `rule_version` and full
`contribution` object, then add the returned `verification_receipt`
to that exact contribution. The service binds the receipt to the task,
rule version and proposed request content. It checks declared artifact
heads again in the commit transaction.

For a Unix deployment with an immutable, content-addressed filesystem, a local
administrator can hash proposal files and issue the same receipt:

```sh
quotemem-team --db "$TEAM_DB" attest-local-artifacts \
  demo operator TASK_ID RULE_VERSION contribution.json --artifact-dir /srv/team/objects
```

Store each output as a regular file named by its lowercase SHA-256 and use
`urn:sha256:<digest>` as its locator. The command checks the actual bytes
before entering the receipt transaction. It checks up to 128 MiB of distinct
output files and declared input files per request by default. Choose
`--max-bytes` for larger objects.
Use an artifact store that enforces immutability and retains committed objects.
Clients resolve these locators through their own access to the same store.
The workspace verifies declared dependency heads at issuance and at commit.
The verifier checks the identified bytes at issuance time. Retention and subsequent access
to the objects remain the responsibility of the artifact store.

If a published artifact needs replacing while other artifacts still use its
revision, an administrator can call `POST /tasks/{id}/retire-artifact` with
`name` and `expected_revision_id`. The default rejects retirement when
current dependents exist. With an explicit `cascade: true`, the service
retires dependent heads, marks affected tasks for review, and invalidates
current task memories atomically. Historical artifact records remain; the
operator can reassign affected tasks for republication. The service never
removes files from the external artifact store.

## Reusable lessons

A memory can include `lesson: {"applicability": "...", "limitations": "..."}`.
Matching contexts include these fields as advisory data. A second task can
record an outcome with `POST /lessons/{revision_id}/feedback` using its
`task_id`, `evidence_id` and `outcome`. Read feedback using
`POST /lessons/{revision_id}/feedback/read`. Feedback remains pinned to the
version it tested and does not publish a correction automatically. Current
authorization governs reading both the lesson and the feedback's evidence.

See [the acceptance record](docs/acceptance.md) for verified behaviors and
remaining coverage.

### Queue a managed upstream withdrawal

A local operator can explicitly queue removal of a **whole QuoteMem memory**:

```sh
quotemem-team enqueue-quote-withdrawal EVIDENCE_ID --forget-entire-upstream-memory
quotemem-team run-quote-withdrawals --url http://127.0.0.1:8765
```

The first command hides all tracked copies of that upstream memory and records
the job in the same transaction. The worker needs `QUOTEMEM_TOKEN` and retries
unfinished jobs at the configured URL. A temporary upstream failure leaves
local copies withdrawn. A changed upstream revision is kept pending for
operator investigation instead of forgetting a newer revision implicitly.
Use this only when authorized to erase that memory from the upstream service.
