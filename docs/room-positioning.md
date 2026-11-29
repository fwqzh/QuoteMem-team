# Room and member positioning

A room stores its purpose, collaboration description and accepted categories.
A membership stores responsibilities, preferences, private categories and
category-specific grants. The latter belongs to the principal in the room,
so two named harness credentials for one person use the same profile.

A room initializes both profiles when it is created, and initializes the
member profile when a person joins. Removing a member immediately takes away
profile access. Rejoining starts a new profile version without the old
grants. Old versions remain available to that member for review.

The routes below are relative to `/v1/workspaces/{workspace}`. Each uses
POST and the caller's bearer credential. Choose `position` for the room and
`member-position` for the caller's profile in the room.

| Route | Body | Who may act |
| --- | --- | --- |
| `rooms/{id}/{target}/read` | `{}` | Room members. Member profiles are limited to the caller. |
| `rooms/{id}/{target}/propose` | `expected_version`, `profile`, `reason`, optional `evidence_ids` | Room members, including their harnesses. |
| `rooms/{id}/{target}/decide` | `version`, `approve` | A maintainer's human credential for the room profile, the member's human credential for their own profile. |
| `rooms/{id}/member-position/update` | Same as propose | The member's human credential. |

Profiles supplied in an edit are complete replacements. Read the current
profile before drafting a change. Approval of a proposal is bound to the
version it started from. The server checks its evidence again at approval.
A room profile can use team evidence or evidence in that same room.
A draft is visible to its author and, for room drafts, to room maintainers.

Issue named credentials from the local operator CLI. Harness and human
credentials must be distributed separately. Existing workspace credentials
can use the proposal routes. They cannot decide proposals or update personal
grants directly.

```shell
quotemem-team credential dfx-workspace alice codex --kind agent
quotemem-team credential dfx-workspace alice pi --kind agent
quotemem-team credential dfx-workspace alice personal --kind human
```

Issuing the same kind and name rotates only that credential. Revoking the
member invalidates all of their credentials. Proposals record the authenticated
credential name independently of any agent or harness name in request text.
