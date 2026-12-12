# QuoteMem-team

QuoteMem-team is a shared memory plugin for teams using DeepSeek Harness, Pi,
or MCP clients. It publishes evidence-backed findings to a Room and lets the
next teammate or agent read the current decision, its author, and the source
quote. When a decision changes or its evidence is withdrawn, the next read
reflects that change. QuoteMem supplies evidence binding and the bundled
HeavenBase runtime stores Room state.

**[一句话建队和加入 · Host and connect](docs/onboarding.md)**
在 Mac 上对能执行终端命令的 DSH 说「按 https://github.com/fwqzh/QuoteMem-team/blob/main/docs/onboarding.md
在本机局域网创建 Backend 团队，生成一条 3 人使用、24 小时有效的邀请指令」。把返回的
`prompt` 私发给同事。每人使用单独的 DSH 环境和设备凭据。只在一台电脑试用时请明确说「仅本机」。

**[执行前检查团队决定 · Decision guard](docs/team-handoff.md#执行前检查团队决定)**
can catch a proposed implementation that conflicts with a confirmed Room
decision. Set `TEAM_DECISION_GUARD=1` in an isolated native DSH profile with
an explicit Room. Review natural-language proposals before they take effect.
For a recognized conflict, DSH asks whether to follow the decision, keep the
original request once, or stop. Try the offline two-member walkthrough with
`python -m quotemem_team.handoff_demo --guard --interactive`.

**[自动积累修复经验 · DSH](docs/team-handoff.md#自动积累修复经验)** lets
teammates reuse fixes from completed development turns. With an explicit Room
and `TEAM_AUTO_LESSONS=1`, the native plugin checks edit and test events before
sharing a short summary. Conflicting fixes and uncertain results stay in the
author's review queue. The DSH input dock shows a non-blocking card for
comparison, approval, local saving or dismissal. Suspected sensitive text
is excluded from automatic capture. [Card behavior and privacy](docs/team-handoff.md#在输入框上方核对记忆).
Try the offline service demo with
`python -m quotemem_team.handoff_demo --lessons --interactive`.

**[团队交接 · Team handoff](docs/team-handoff.md)** finds explicit decisions
in imported Room conversations and prepares a private draft for the importer.
Review the original messages and the previous plan, then confirm or dismiss
the draft. A new teammate can see what changed, why, and who owns the work.
Try `python -m quotemem_team.handoff_demo --interactive` after installation.
The temporary local Room needs no model key.

An optional [DeepSeek decision scan](docs/semantic-decisions.md) checks
imported conversations for less explicit commitments. It runs on request
in one configured Room. The importer reviews the quoted messages before
any decision becomes shared. The default flow makes no discovery model calls.

Use [Trace changes](docs/decision-changes.md) to compare a discussion with
earlier plans in the same channel. The private review shows who raised an
objection and which messages support a replacement. Only a member can
approve a change anchored to the current reviewed plan.

Try an [incident handoff](docs/incident-handoff.md) to see an on-call agent
recover a rollout decision that changed mid-incident. The
[DSH trial](docs/dsh-room-intake.md#two-person-trial) covers live plugin setup.
For the combined accuracy and permission score, see the
[Team Memory Score](docs/team-memory-score.md).
On GroupMemBench, the local MiniLM policy scored **475/715 (66.43%)** in
its best full run and **464/715 (64.90%)** on a fresh replay, with
DeepSeek-V4-Flash answering and judging both runs.
[Protocol and per-question scores](docs/benchmark-coverage.md#groupmembench).

## Run the demo

Requires Python 3.12 or later. Install the package and run the example from the repository root:

```sh
python3 -m pip install .
python3 -m examples.two_agents --incident-handoff
```

The incident demo runs a local HTTP service with disposable credentials
and fixture quotes. It reads the Room using the same MCP adapter as a
connected agent. The package installs `quotemem-team` and `quotemem-team-mcp`.
For the task-handoff demo with a persistent workspace, issue credentials
and start the service:

```sh
export ALICE_TOKEN="$(python3 -m quotemem_team member demo alice)"
export BOB_TOKEN="$(python3 -m quotemem_team member demo bob)"
python3 -m quotemem_team serve &
TEAM_PID=$!
```

Once the server is listening, use the same shell to run the example:

```sh
python3 -m examples.two_agents
kill "$TEAM_PID"
```

Use `--data-dir /path/to/workspace` before the subcommand to select a different
private HeavenBase workspace. Existing `team.sqlite3` files must be migrated
with `quotemem-team migrate-sqlite team.sqlite3 team-authority` while the old
service is stopped.
The server listens on loopback. The demo uses synthetic quotes and a fresh
database. For clients on other machines, follow the
[single-node HTTPS deployment guide](docs/deployment.md).

Python clients can import `WorkspaceClient` and `apply_context_patch` from
`quotemem_team.client`. The demo uses both over the same HTTP API available to
MCP and other hosts.

## HTTP API

Send `Authorization: Bearer <member-token>` and JSON to
`/v1/workspaces/{workspace}`. All data endpoints below use POST.

| Path | Request and behavior |
|---|---|
| `/identity` | Empty JSON object. Returns the authenticated workspace, principal and role. |
| `/rooms` | An administrator creates a `room_id`, with optional `name` and `kind`. The creator becomes maintainer. |
| `/rooms/list` | Empty JSON object. Lists the caller's current room memberships. |
| `/rooms/{id}/members` | A maintainer sets `principal` to `member`, `maintainer`, or `remove` using the `role` field. |
| `/evidence` | `scope`, `source`, `quote` and optional `evidence_mode`. Creates a source binding. |
| `/memories` | Writes a private version or proposes a shared version. Pass `key`, `scope`, `kind`, and either an `evidence_id` and `assertion` or an owned `source_revision_id`. Use `expected_revision_id` to replace a current version. |
| `/memories/{revision_id}/confirm` | The author or an authorized administrator confirms the exact proposed version. |
| `/memories/{revision_id}/withdraw` | The author or an authorized administrator withdraws the exact version. Dependent memories become unavailable. |
| `/receipts/{receipt_id}/read` | Read the withdrawal chain for an authorized target. |
| `/receipts/{receipt_id}/verify` | Verify a signed receipt and check whether the chain is current. |
| `/memories/mine` | Lists the caller's shared versions and their states. |
| `/memories/{revision_id}/readers` | The version author can look up authorized context deliveries by principal, `context_id` and `generation`. |
| `/contexts` | `query`, optional `max_items`, `budget_bytes`, `required_keys`, `ttl_seconds` and `shared_only`. Shared-only selection excludes private memories and can include confirmed decisions after lexical matches. Required keys resolve team-visible memory and preserve an explicit unavailable slot. Returns items and a context generation. The budget covers the canonical JSON items array. |
| `/states` | `room_id` plus optional `key` or `keys`, `at_seq`, `principal`, `limit` and `history`. Reads the Room current state, logical validity intervals, revision history, or a principal belief. See [the state view](docs/state-view.md). |
| `/contexts/{id}/validate` | `generation`. Reports whether recomputing the same authorized view changes its output. |
| `/contexts/{id}/refresh` | `generation`. Returns `base_generation`, new `generation`, `remove`, `upsert` and `order`. Apply removals and upserts by revision ID, then use the returned order. If the base generation is stale, rebuild the context. |
| `/evidence/{id}/read` | Empty JSON object. Returns a currently readable source binding. |
| `/evidence/{id}/restrict` | Empty JSON object. The owner or a team administrator can restrict previously shared evidence to its owner. Dependent assertions then stop appearing in current and historical reads. |
| `/memories/{id}/history` | Empty JSON object. Returns up to 100 readable versions, newest first. Superseded versions remain readable while their sources are authorized. |
| `/evidence/{id}/withdraw` | Empty JSON object. The owner or a team administrator can make an eligible source unavailable. |

Private is the default scope. `team` is visible to all members of the workspace.
`role:reviewer`, for example, is available to members issued a credential with
`member WORKSPACE PRINCIPAL --role reviewer`. A member can publish to their own
role, the team, their private scope, or any `room:<id>` they belong to. The
legacy `team` scope keeps its workspace-wide behavior. The explicit `room:team`
scope follows membership in the default room. Independent rooms can have
different current versions for the same key. Derived room memories can use
team material and sources or dependencies within their own room.

Shared proposals require a verified QuoteMem binding, with an explicit
`allow_declared: true` override for declared sources. Recipients can distinguish
verified and declared evidence. A verified binding establishes that the quote
exists at the source. The author or an administrator with access confirms the
conclusion before peers can retrieve it as the current version.

`reference` shows the source label, `quote` includes the original quote, and
`attestation` omits both fields. `reference` is the default. To share from a
private version, pass `source_revision_id` and optionally `evidence_mode`.
The resulting room version has its own assertion and cropped evidence.
Editing the private version preserves the shared snapshot. Withdrawing the
original evidence invalidates it. The service controls future reads and
refreshes. Previously delivered copies remain with their recipients.

Each request derives the workspace, principal and role from the registered
credential. A role or room membership change invalidates existing contexts.
Rebuild on HTTP 410 `context_audience_changed`. An optional `Idempotency-Key`
deduplicates retries of the exact request. Replayed receipts are checked
against current access.

### QuoteMem-style Add and Search

Start the service with a workspace name to enable two additional routes on the same
loopback listener. The example assumes an existing workspace `demo`, a room
`payments`, and a Team bearer token for a member of that room.

```sh
quotemem-team --data-dir team-authority serve --compat-workspace demo --port 8770
```

```sh
curl -sS http://127.0.0.1:8770/add -H "Authorization: Bearer $TEAM_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"user_id":"payments","session_id":"handoff","request_id":"r1","source_metadata_version":1,"messages":[{"role":"user","speaker":"Li","content":"Mina owns the rollout."}]}'
curl -sS http://127.0.0.1:8770/search -H "Authorization: Bearer $TEAM_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"user_id":"payments","query":"Who owns the rollout?","top_k":10}'
```

`user_id` identifies an existing room and the bearer token identifies the caller.
Add publishes each nonempty message as one quoted Team memory in a single
transaction. A retry by the same principal with the same room, session,
request ID and normalized messages returns the original acknowledgment. A
conflicting payload returns HTTP 409. Rooms with an intake policy require the
existing intake route. Use `source_metadata_version: 1` to retain speaker names.
The Team message limit is 4,000 characters and the HTTP body limit is 64 KiB.

Search returns `{"data":[{"id":"…","content":"…"}]}` with up to `top_k`
visible confirmed revisions (default 10, maximum 100). It uses the same
room context and delivery tracking as the Team context API. Lexical search
is available after commit. Hybrid search uses the existing room semantic
index and configured query embedder. Historical queries, option-conditioned
search and custom time ordering return HTTP 422.

## Import a QuoteMem quote

A local administrator can import an exact readable revision from a managed QuoteMem
service. Set `QUOTEMEM_TOKEN` in the operator's shell and run:

```sh
python3 -m quotemem_team import-quote demo alice USER_ID MEMORY_ID REVISION_ID
```

The command verifies the returned revision and UTF-8 byte span before creating
an evidence binding. It returns an evidence ID for publishing a memory. Reading
that binding returns structured QuoteMem provenance, including the memory and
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
See [withdrawal receipts](docs/deletion-receipt.md) for the receipt, offline verification, and single-user AMLB trial.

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

An operator can provision a group in one transaction.

```sh
quotemem-team --data-dir team-authority join demo --members alice:admin bob:member --url http://127.0.0.1:8770
```

The command prints one JSON line per participant with a new token, a DSH
stdio MCP configuration and the `dsh_bundle` directory. Give each participant
only their own line through a private channel. `quotemem-team-mcp` must be on the
participant's local PATH. A conflicting principal rolls the entire batch back.

Operators can use the same room permissions through the CLI.

```sh
quotemem-team --data-dir team-authority room-create demo alice backend
quotemem-team --data-dir team-authority room-add demo alice backend bob
quotemem-team --data-dir team-authority room-list demo bob
quotemem-team --data-dir team-authority room-remove demo alice backend bob
```

Start the HTTP service, then configure the host to launch the stdio bridge
with a separate member credential per Agent:

```sh
TEAM_WORKSPACE=demo TEAM_TOKEN="$ALICE_TOKEN" python3 -m quotemem_team.mcp
```

Set `TEAM_URL` to a custom loopback HTTP or HTTPS endpoint as needed. Set
`TEAM_CA_FILE` to a PEM certificate bundle if the site uses a private CA. The bridge
uses the same workspace API and offers memory, evidence withdrawal, context,
task, proposal and lesson feedback tools. Keep
watching and applying context changes in the host; the bridge carries tools
over stdio and does not edit the host's model prompt.

## Install in DeepSeek Harness

For policy-aware Room intake and automatic recall, use the
[native DSH setup](docs/dsh-room-intake.md). It covers the test profile,
Room selection, and the member's approval workflow.

Each participant installs this project locally so `quotemem-team-mcp` is
available on their PATH. The team operator runs `join` and gives each person
their own connection values for the explicit MCP bundle.

1. In DeepSeek Harness, open **Plugins** and select **Add plugin**.
2. Select the local directory printed by `quotemem-team dsh-bundle`. This is
   the `dsh_bundle` directory that `join` reports on the operator's installation.
3. Set `TEAM_URL`, `TEAM_WORKSPACE`, and `TEAM_TOKEN` in the installed stdio
   entry's environment settings. A CLI-launched profile can supply those
   same values as environment variables. Run `workspace_identity` through
   the MCP tools to verify the active principal.

| Host | Access |
| --- | --- |
| DeepSeek Harness with the native bundle | Room intake, draft preview, request-time shared recall, Room state, decision handoffs and an author panel |
| DeepSeek Harness with the MCP bundle | Explicit tools for listing your rooms, recall, proposing, confirmation and withdrawal |
| Codex and other MCP clients | Explicit tools through the stdio bridge |
| Pi extension | Room intake, Room state, decision handoffs and request-time refresh for a configured selector |

The MCP bridge leaves prompt assembly to the host. For a declared source,
pass `allow_declared: true` only when the user explicitly accepts it.

### Automatic recall and shared memory panel

Select the directory from `quotemem-team dsh-bundle --native` in **Add plugin**
and set the same connection values. Set `TEAM_ROOM_ID` to select a specific
Room for automatic recall, intake and `memory_share` proposals. An explicit
`scope` on a proposal takes precedence. With no configured Room, proposals
still default to `room:team`. In an active conversation, open
**Shared memory** under the composer to review proposals, confirm a version,
see context deliveries, or withdraw it. The `memory_share` tool creates the
proposal. `memory_confirm` guides the author to confirm that exact revision in
the panel for legacy proposals. Rooms with a configured policy use
`memory_room_intake`. `memory_context` runs an explicit lookup.

In an ordinary Room, use `memory_handoff_propose` to submit a decision for
confirmation. A teammate can enter its key in **Shared memory → Team handoff**,
run `/team-handoff gateway-release`, or ask the agent to call `memory_handoff`.
Review suggested decisions in **Shared memory → My decision drafts** or
`quotemem-team review-handoffs demo launch`. To also capture short decision
messages from the DSH user, opt in with `TEAM_HANDOFF_CAPTURE=1` and configure
`TEAM_ROOM_ID`. See the [worked example](docs/team-handoff.md) for privacy,
scope, updates and source withdrawal.

The native integration selects shared memory from the latest user request,
refreshes its own block before the provider call, and appends the Room's
current state when `TEAM_ROOM_ID` is configured. It keeps the personal
QuoteMem message source intact. The author panel shows which context responses
included a version. A delivery record tracks the server response, and an
earlier reply can still contain material that was available when it was made.

## Validation benchmark

Run `python3 -m examples.five_minutes` to provision five disposable clients and
check visibility, indistinguishable errors, cascading withdrawal and private
isolation in a project room.

Run `python3 -m examples.benchmark_validate_checkpoint` to compare warm
validation after 0, 130 and 1,000 unrelated writes. The first check after a
large unseen burst can reselect before the next check uses the saved watermark.

Run `python3 -m examples.replay_validation` for 1,100 mixed-write checks
against full selection and a workspace-watermark comparison. See the
[acceptance record](docs/acceptance.md) for the measured counts.
Run `python3 -m examples.compare_contributions` to compare two independent
writes and the two commit orders for a report with a versioned input.

Run `python3 -m examples.benchmark_validation` from the repository root. It checks
the refreshed result against full selection after each shared write. This workload
measures the safe fast path for lower-ranking inserts after a count-limited view
fills. Selected-item changes, dependency changes, and uncertain event ranges
still use full selection. The measurements cover local storage code, not
end-to-end harness latency.

## Pi request-time context

With Pi 1.6.1, add the extension explicitly for a test session:

```sh
TEAM_WORKSPACE=demo TEAM_TOKEN="$BOB_TOKEN" TEAM_CONTEXT_QUERY=migration \
  pi -e adapters/pi/extension.mjs
```

Set `TEAM_TASK_ID` to include one task and its artifact references. This extension
holds the selected context only in process memory and replaces its block on
each model request. It omits the block if refresh is unavailable. The fixed
selector avoids automatically uploading conversation history. Use the MCP
bridge for explicit shared writes. Hosts and models can retain their own
copies or produce derivatives of data they received.

Test the handler with `node --test adapters/pi/test.mjs`. Set
`PI_BIN=/path/to/pi` when running the Python suite to also run the real Pi
process against a local scripted endpoint, without any external model calls.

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
quotemem-team --data-dir "$TEAM_DATA_DIR" attest-local-artifacts \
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

## License

MIT. See [LICENSE](LICENSE). The service installs the separately distributed
QuoteMem package and uses its bundled HeavenBase runtime.
