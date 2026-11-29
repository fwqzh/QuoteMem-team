# Room intake in DeepSeek Harness

Use the native DSH bundle to submit Room work and recall shared memory at
provider request time. Start with a disposable DSH profile and a separate
Team workspace.

1. Configure the Team server's classifier with `TEAM_SHARING_MODEL_URL`
   (OpenAI-compatible base URL), `TEAM_SHARING_MODEL`, and
   `TEAM_SHARING_MODEL_KEY`. The classifier receives the work record,
   explicitly attached evidence the member may read, the task context, the
   two current profiles and a short history of the member's decisions.
2. Create a Room with its categories and issue a named `agent` credential
   for DSH. Keep the member's `human` credential outside the Harness
   environment.
3. Register Room-visible source evidence with the human credential. A DSH
   agent can register private evidence for its own use. It can publish a
   grounded excerpt through Room intake according to policy.
4. In DSH, configure `TEAM_URL`, `TEAM_WORKSPACE`, `TEAM_TOKEN` and
   `TEAM_ROOM_ID`. Install the bundle printed by
   `quotemem-team dsh-bundle --native` in the test profile.
5. Use `memory_room_intake` to submit a work record and the IDs of its
   supporting quotes. Keep the same `operation_id` when retrying the same
   submission. The server returns shared, private and pending candidates.
   `/team-intakes dfx` lists pending intakes. Run
   `/team-intake-review dfx <intake-id>` for the exact excerpt, audience
   and cited evidence of each draft.

For an isolated CLI trial, start with a new state directory. Run both the
installation and the test prompt in the same shell with the agent connection
values above.

```sh
trial_dir=$(mktemp -d)
export DSH_HOME="$trial_dir/dsh" DSH_AGENTS_HOME="$trial_dir/agents"
dsh plugin --profile headless add --offline "$(quotemem-team dsh-bundle --native)"
dsh --profile headless --json '查一下 DFX 已共享的排障结论'
```

The server compares the model's proposed excerpt against original evidence
using QuoteMem's UTF-8 quote locator. It requires separate evidence registered
in the same Room and visible to the proposed audience before publishing.
A member can say “这次先留给我” or set `private_only` for a private record. Room membership,
Room categories, the member's grants and source visibility are checked
before the write. A Room stays governed by intake once it has an approved
policy with a purpose, collaboration scope or categories.

Open the separate interactive review CLI when a draft needs a decision.

```sh
quotemem-team review-room-intake WORKSPACE ROOM INTAKE_ID --url https://TEAM
```

The CLI prompts for the human credential and displays the complete pending
draft set before asking for each choice. `once` applies only to that draft.
`always` also adds or widens the matching category grant in a new member
position version. `dismiss` records feedback. Approval does not widen
evidence access. The reviewer can shorten a draft to an exact excerpt, and
later classifier requests receive a category-level signal about that edit.
If the original support is restricted, supply an already
shareable source that contains the same excerpt. Every approval rechecks
the live Room, member and evidence. Drafts and their rationales are limited
to the member who submitted them.

In a later DSH request, the plugin searches the configured Room's authorized
postings and refreshes the shared block before the provider sees it. Private
drafts and withdrawn shared revisions are excluded from that block.

Run the headless DSH test with a real `DSH_BIN` and the pinned Python
dependencies. The fixture drives the DSH native tool through its actual
provider loop, verifies that a second DSH session finds the exact excerpt,
and confirms it is gone from that session's next provider request after
withdrawal. The fixture supplies synthetic model responses and does not
change the daily DSH profile.

## Room setup and policy changes

Issue a named DSH agent credential with
`quotemem-team --data-dir PATH credential WORKSPACE MEMBER dsh --kind agent`.
Issue the separate human credential with a different name and `--kind human`.
The Team HTTP API accepts the following `POST` operations under
`/v1/workspaces/WORKSPACE`.

| Route | Body and caller |
| --- | --- |
| `/rooms` | Administrator credential. Send `room_id` and `position` with `purpose`, `collaboration` and `categories`. |
| `/rooms/ROOM/members` | Room maintainer. Send `principal` and `role`. The new member starts with an empty sharing profile. |
| `/rooms/ROOM/position/propose` | Room member. Send the `expected_version`, proposed `profile` and a `reason`. |
| `/rooms/ROOM/position/decide` | Room maintainer's human credential. Send the proposed `version` and `approve`. |
| `/rooms/ROOM/member-position/update` | Member's human credential. Send the `expected_version`, proposed `profile` and a `reason`. The profile can set `responsibilities`, `preferences`, `grants` by category and `private_categories`. |
| `/evidence` | Member's human credential for a governed Room. Send `source`, `quote`, `scope: room:ROOM` and `evidence_mode: quote`. |

Use `/rooms/ROOM/position/read` and `/rooms/ROOM/member-position/read` for the
current versions. Include the fields to retain when sending a new profile.
Withhold the human credential from the DSH agent profile.
DSH can read and propose either profile with `memory_room_position_read`
and `memory_room_position_propose`. Set `member: true` for the caller's
membership profile. Proposals wait for a separate human decision.

## DFX acceptance run

The test uses DSH 0.2.2-rc.5, Pi 1.6.1 and the Codex CLI. Codex submits the
first record through MCP. Pi uses a separate credential for the same person
and publishes the next rollout check after the Room and member policy updates.
DSH, authenticated as the other member, finds the authorized root cause and
new rollout check in its next provider request. The older rollout draft,
private log and personal note are absent. When the root-cause evidence is
withdrawn, automatic recall in the resumed DSH session and the next Pi run
both omit that root cause. Codex's explicit MCP refresh returns its removal.

One local run measured 1,992 ms for DSH, 359 ms for Pi and 273 ms for Codex
from the withdrawal acknowledgement to the provider request reflecting the
change. The requests were started immediately and include host startup.
These measurements use scripted responses on loopback. The [storage
benchmark](storage-boundaries.md#local-scale-check) measures authority latency
separately.
