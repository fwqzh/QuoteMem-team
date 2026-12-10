# State View

The State View is a read-only projection over the versions a Room already
authorizes. It separates three things that flat retrieval conflates:

1. **Evidence vs state.** A message is evidence. A decision or plan is state.
2. **Current vs historical.** Every state has a logical validity interval,
   so "what is true now" and "what was true at event N" are different reads.
3. **Team state vs speaker belief.** The Room head is the team position; each
   author's latest visible revision is that speaker's belief.

The projection does not introduce a second authority. `memories.current`
remains the only head pointer, and withdrawal, confirmation, visibility, and
evidence rules still come from the existing store.

## External references

- **EGMemory** keeps message-level evidence and an explicit active state, and
  updates the state through propose-verify-commit. The State View adopts the
  separation and the revision history, without adding an LLM to the read path.
- **TOKI** argues for bitemporal contradiction resolution. The view starts
  with logical time (`seq`) and leaves wall-clock valid time as an extension.
- **MemOps** treats memory as lifecycle operations. Revision intervals make
  supersession and withdrawal observable instead of implicit.
- **GroupMemBench** asks speaker-grounded and audience-conditioned questions.
  The `principal` read exposes per-speaker beliefs; the Room head stays the
  team position.
- **CoMemBench** evaluates task-conditioned boundaries. The view never crosses
  a Room boundary: membership is checked before any state is returned.

## Data model

No new tables. The view derives intervals from existing rows:

- `memories.current` - the current head per `(workspace, scope, key)`.
- `versions` - assertion, kind (`observation`/`decision`), state
  (`proposed`/`confirmed`/`withdrawn`), author, evidence.
- `memory_event_heads` - for each head change, the previous and next revision
  and its event `seq`.
- `evidence` - source, mode, quote, withdrawal flag.

For a revision `R`:

- `valid_from_seq(R)` is the first event whose `next_revision = R`.
- `valid_to_seq(R)` is the first event whose `previous_revision = R` and whose
  `next_revision` is not `R` (a supersession or a withdrawal). It is absent
  while `R` is the current head.
- `dependencies(R)` are the visible parent revisions in
  `version_dependencies`; they carry the evidence chain without crossing a
  Room boundary.
- The interval is half-open: `[valid_from_seq, valid_to_seq)`.

`seq` is the workspace event sequence, not wall-clock time. It is sufficient
to answer "what did the team believe before the last decision?" deterministically
and without clock skew.

## Invariants

1. **Authority does not move.** The view never writes; `memories.current` and
   `versions.state` remain the only authority.
2. **Visibility first.** `rooms.require_member` runs before any row is read,
   and `visible_sql` is applied in every query. A non-member receives
   `404 not_found`, identical to a missing room.
3. **No state from invisible evidence.** Revisions follow the same
   `sharing.revision_acl` as history; withdrawn evidence never contributes a
   quote to the response.
4. **Withdrawal closes the interval.** Withdrawing the current head clears
   `memories.current` and closes the old interval; the key remains present with
   `current: null` and its visible history.
5. **Proposals are beliefs, not team state.** A proposed revision is visible
   only to its author or an administrator, exactly as in history.
6. **No cross-Room fallback.** The view reads the exact `room:<id>` scope; it
   does not silently fall back to `team` or another Room.

## API

`POST /v1/workspaces/{workspace}/states`

| Field | Meaning |
|---|---|
| `room_id` | Required. The Room whose state is read. |
| `key` | Optional. Return one key with its history. |
| `keys` | Optional. Return up to 20 named keys from the same Room. Use either `key` or `keys`. |
| `query` | Optional search text. Rank states by their keys and the wording of confirmed, visible revisions. Named keys can narrow the search. |
| `at_seq` | Optional non-negative event sequence. Return the state valid at that point. |
| `principal` | Optional. Return that principal's latest visible belief. |
| `limit` | Optional 1-500, default 100. Caps returned keys. |
| `history` | Optional boolean, default true. Set false for a compact current-only response. |

Response:

```json
{
  "room_id": "backend",
  "at_seq": null,
  "principal": null,
  "states": [
    {
      "key": "launch-date",
      "current": {
        "revision_id": "...",
        "assertion": "Launch on 2025-08-10",
        "kind": "decision",
        "state": "confirmed",
        "author": "alice",
        "valid_from_seq": 412,
        "valid_to_seq": null,
        "current": true,
        "dependencies": [],
        "evidence": {"id": "...", "source": "log:12", "evidence_mode": "quote", "quote": "..."}
      },
      "history": [
        {"revision_id": "...", "valid_from_seq": 380, "valid_to_seq": 412, "...": "..."}
      ]
    }
  ]
}
```

The same `history` array is ordered newest first. `current` is `null` when the
key has no confirmed head (for example, after a withdrawal). A key with no
current head is omitted from the default all-current view. Use `key` or
`keys` to read its visible history.

With `query`, the reader ranks matches before applying `limit`. Earlier
wording can find a decision whose selected revision uses different
terminology. For example, a search for the retired queue name can return
the current routing decision. `match.kind` explains whether the match came
from the key, the selected revision or an earlier revision. The matching
revision ID is available for an explicit history read. `history: false`
keeps the response to the selected revision and its match metadata.

For a query with `at_seq`, both wording matches and the returned history
use only confirmed, visible revisions established by that sequence. When
the query also specifies a principal, only their versions contribute to
the search and the returned belief. The normal withdrawal and audience
checks apply to earlier wording as well as the selected revision.

## Host injection

When the native DSH bundle has `TEAM_ROOM_ID` configured, it looks up state
for the keys actually returned by shared recall. It adds author, kind, and
logical start sequence to the model prompt when the state revision matches
the recalled revision. The record and its evidence remain in the recalled
context. An unavailable or changed state lookup leaves that recall usable.
DSH and MCP expose `memory_state` for explicit current, historical, and
speaker-specific queries. Either adapter can use `query` when the caller
knows the subject or earlier terminology and needs to find the relevant
key. The native DSH adapter uses the configured Room unless the caller
names one. The service checks access in either case.

## Benchmark mapping

| Question shape | Read |
|---|---|
| "What is the current plan/status?" | default view, `kind=decision`, current head |
| "What changed / what was true on date X?" | `at_seq` plus `history` |
| "What does Alice think?" | `principal=alice` |
| "Why did we decide this?" | evidence on the current revision and its dependencies |
| Multi-hop across topics | current state per key plus evidence chunks |

The default GroupMemBench adapter publishes one key per chunk. The
context-only option `--decision-reports` also imports explicit before-and-after
reports into a separate temporary Room. Both versions link to exact ranges in
the same original message. The view preserves the source author and labels
tentative language as a proposal. The head represents the latest wording in
that report. Confirming a team decision still requires the Room's normal
decision workflow.

The export appends up to two matching reports to the ordinary keyword or
BM25 passages. It uses only the question, speaker, and transcript. On the
pinned 715-question archive the importer found 18 reports, 15 of them
tentative. The offline audit checked the exact offsets, original authors,
and earlier logical snapshot for all 18 pairs. The query route activated
on 13 questions, including 11 knowledge updates. Four were errors in the
frozen 475/715 MiniLM run. One acquired a searchable reference phrase that
the MiniLM context lacked. Code paths that activate on only those questions
can recover at most four of the observed errors. This audit evaluated
exposure to source evidence and made zero hosted model calls.

For a local six-question export using the pinned benchmark checkout:

~~~sh
python -m examples.groupmem \
  --dataset-dir groupmem-source --domain Healthcare --per-type 1 \
  --export-contexts --decision-reports --output /tmp/groupmem-reports.json
~~~

The local lineage fixture covers decision discovery through old wording.
It wrote two confirmed revisions for each decision through the real Room
authority. All 25 searches at each size found the corresponding current
revision without a known key. Median query time was 3.69 ms at 100 decisions
and 37.63 ms at 1,000. The query scans the authorized Room revision
projection before applying the result limit. This fixture measures state
retrieval independently of model answering.

## Read-time ordering (negative result)

A first read-time policy prepended the passage with the latest message
timestamp for the 17 Healthcare knowledge-update questions. It answered
5/17, below the 7/17 baseline with relevance order. "Newest first" is not
the same as "current state first": the latest message is often coordination
chatter, and the state-carrying message can be earlier. A useful state-first
policy needs an explicit state key, not a timestamp sort.

## Keyword state pilot (negative result)

A first state builder published the latest decision-cue message per
`(channel, topic)` as a `kind=decision` memory (30 states for Healthcare).
Prepending the best-matching state to the ten evidence passages scored
6/17 on knowledge update and 2/7 on term ambiguity, below the 7/17 and 3/7
baselines. The cue messages were often coordination chatter, and the
prepended state displaced a better evidence passage. Keyword extraction is
therefore not enough; the next iteration derives a short state summary with
an explicit model call and treats it as a reranking signal rather than a
replacement for evidence.

## Summary state pilot (negative result)

A second builder asked `qwen4-max` for a two-to-three sentence state per
`(channel, topic)` (30 states, 50 recent messages of context each). The
summaries were more specific than the keyword states, but the 24-question
Healthcare subset still scored 6/17 on knowledge update and 2/7 on term
ambiguity, indistinguishable from the keyword pilot and below the 7/17
and 3/7 baselines. Replacing an evidence slot with a state passage is not
the lever. The next attempt should use state as a **reranking or
verification signal** over evidence, not as another passage.

## Limitations and next steps

- **Logical time only.** The view does not yet store `observed_at` or a
  wall-clock `valid_from`. Adding `valid_from`/`valid_to` to `versions` is the
  natural migration once a caller needs date arithmetic.
- **Legacy heads.** A head without a `memory_event_heads` row has
  `valid_from_seq: null`; it is treated as valid from the beginning.
- **Withdrawn revisions** are hidden by the existing `revision_acl`; the view
  reports the interval close on the superseded revision but not the withdrawn
  revision itself.
- **Next:** add `state_first` to context assembly (current decisions before
  relevance-selected evidence), then publish per-topic and per-speaker keys in
  the benchmark adapter so `at_seq` and `principal` are exercised end to end.
