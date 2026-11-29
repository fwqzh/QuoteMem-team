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
3. In DSH, configure `TEAM_URL`, `TEAM_WORKSPACE`, `TEAM_TOKEN` and
   `TEAM_ROOM_ID`. Install the bundle printed by
   `quotemem-team dsh-bundle --native` in the test profile.
4. Use `memory_room_intake` to submit a work record and the IDs of its
   supporting quotes. Keep the same `operation_id` when retrying the same
   submission. The server returns shared, private and pending candidates.
   `/team-intakes dfx` lists pending intakes. Run
   `/team-intake-review dfx <intake-id>` for the exact excerpt, audience
   and cited evidence of each draft.

The server compares the model's proposed excerpt against original evidence
using QuoteMem's UTF-8 quote locator. It requires separate evidence visible
to the proposed audience before publishing. A member can say
“这次先留给我” or set `private_only` for a private record. Room membership,
Room categories, the member's grants and source visibility are checked
before the write. A direct legacy publication cannot bypass the intake in a
Room configured with categories.

Open the separate interactive review CLI when a draft needs a decision.

```sh
quotemem-team review-room-intake WORKSPACE ROOM INTAKE_ID --url https://TEAM
```

The CLI prompts for the human credential and displays the complete pending
draft set before asking for each choice. `once` applies only to that draft.
`always` also adds or widens the matching category grant in a new member
position version. `dismiss` records feedback. Approval does not widen
evidence access. If the original support is restricted, supply an already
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
