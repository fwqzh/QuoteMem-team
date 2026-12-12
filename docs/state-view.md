# State View

The State View is a read-only projection over the versions a Room already
authorizes. It separates three things that flat retrieval conflates:

1. **Evidence vs state.** A message is evidence. A decision or plan is state.
2. **Current vs historical.** Every state has a logical validity interval,
   so "what is true now" and "what was true at event N" are different reads.
3. **Team state and attribution.** The Room head is the team position.
   A member can import someone else's words. The recorded member and the
   speaker label are separate fields, and neither establishes task ownership.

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
  Use `principal` for a member's own versions and `speaker` for imported chat.
- **CoMemBench** evaluates task-conditioned boundaries. The view never crosses
  a Room boundary: membership is checked before any state is returned.

## Data model

The view reads the following records.

- `memories.current` - the current head per `(workspace, scope, key)`.
- `versions` - assertion, kind (`observation`/`decision`), state
  (`proposed`/`confirmed`/`withdrawn`), author, evidence.
- `memory_event_heads` - for each head change, the previous and next revision
  and its event `seq`.
- `room_intervals` - one row per Room activation, kept across journal
  compaction. Migration 20 reconstructs intervals from retained head events.
- `room_messages` - the optional speaker and session labels of a compatible
  import. `recorded_by` is the authenticated writer. Labels are unverified.
- `evidence` - source, mode, quote, withdrawal flag.

For a revision `R`:

- `valid_from_seq(R)` starts the latest activation visible at the query sequence.
- `valid_to_seq(R)` closes that activation. A later restoration starts a
  separate interval. Future replacement events stay hidden from past reads.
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
4. **Withdrawal takes precedence.** A withdrawn record and decisions that
   depend on it disappear even from past reads. Keys with no visible records
   may be absent. An earlier plan never becomes current just because a
   prerequisite was withdrawn.
5. **Confirmation required.** Drafts are excluded from the state view.
6. **No cross-Room fallback.** The view reads the exact `room:<id>` scope; it
   does not silently fall back to `team` or another Room.

## API

`POST /v1/workspaces/{workspace}/states`

| Field | Meaning |
|---|---|
| `room_id` | Required. The Room whose state is read. |
| `key` | Optional. Return one key with its history. |
| `keys` | Optional. Return up to 20 named keys from the same Room. Use either `key` or `keys`. |
| `at_seq` | Optional non-negative event sequence. Return the state valid at that point. |
| `principal` | Latest confirmed version by a member per key, excluding chat imports. |
| `speaker` | Exact label on imported chat. May be combined with `session_id`. |
| `session_id` | Exact imported conversation ID. Neither import filter can be combined with `principal`. |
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

## Host injection

With attribution filters, the outer `current` is the latest matching version
per key at the requested sequence. Its own `current` boolean says whether it
was also the active team version. Use [team handoff](team-handoff.md) to
read the team decision, responsibility fields and cited conversations together.

When the native DSH bundle has `TEAM_ROOM_ID` configured, it looks up state
for the keys actually returned by shared recall. It adds author, kind, and
logical start sequence to the model prompt when the state revision matches
the recalled revision. The record and its evidence remain in the recalled
context. An unavailable or changed state lookup leaves that recall usable.
DSH also exposes `memory_state` for explicit current, historical, and
speaker-specific queries. It uses the configured Room unless the caller
names a Room, then checks the caller's access at the service.

## Benchmark mapping

| Question shape | Read |
|---|---|
| "What is the current plan/status?" | default view, `kind=decision`, current head |
| "What changed / what was true on date X?" | `at_seq` plus `history` |
| "What did Alice record herself?" | `principal=alice` |
| "What did the imported chat attribute to Alice?" | `speaker=Alice` and optional `session_id` |
| "Why did we decide this?" | evidence on the current revision and its dependencies |
| Multi-hop across topics | current state per key plus evidence chunks |

The GroupMemBench adapter currently publishes one unique key per chunk, so the
view exposes no supersession there. To exercise the state layer, the adapter
must publish by topic or speaker key; that is the next integration step.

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
- **Legacy heads.** A head whose start was compacted before migration can
  still be read as current with `valid_from_seq: null`. It is excluded
  from `at_seq` reads because its start is unknown.
- **Withdrawn revisions** are hidden by the existing `revision_acl`; the view
  reports the interval close on the superseded revision but not the withdrawn
  revision itself.
- **Next:** add `state_first` to context assembly (current decisions before
  relevance-selected evidence), then publish per-topic and per-speaker keys in
  the benchmark adapter so `at_seq` and `principal` are exercised end to end.
