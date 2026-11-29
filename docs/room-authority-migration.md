# QuoteMem authority for Team rooms

## Source check

The Team P4 service owns the full memory record in its SQLite store.
`quotemem_bindings` verifies an exact upstream evidence revision, but does
not make the upstream service the authority for a shared memory.

QuoteMem 0.3.3 contains a native `project` scope. Its `Writer.register_scope`
can initialize that scope using a fresh `PrincipalGrant`. The public Add,
Search, List and Forget orchestration uses exact `user` scopes. In
particular, the Agent HTTP bearer token and a payload's `user_id` do not
establish a relationship between a person and a project. Sending a Room ID
as that field would inherit those limitations.

The Writer's `commit_rows` accepts typed row post-images under a scoped
execution ticket and compares the expected head, writes counters and an
idempotent journal, and publishes the new read view while it holds the
mutex. It does not accept an arbitrary new evidence row. Evidence starts
at an admitted reception. A standard revision also binds its exact source
candidate and policy release. A Room publication producer needs to honor
those contracts or explicitly extend them. Running a new Add through the
personal HTTP interface would let the extractor change the approved text.

## Verified scope binding

`RoomScope` derives a canonical project identity from an explicit workspace,
room and audience. One member's named harness credentials resolve to the
same person. Private partitions additionally name the member. Maintainer
partitions require the live Room role. A Room grant is issued inside an
authenticated Team transaction and grants exactly one project partition.

`examples/probe_room_scope.py` exercises the authenticated binding against
the real QuoteMem Writer and bundled HeavenBase. It checks replay of the
scope controls, independent device credentials, wrong-scope rejection,
membership removal, private visibility and maintainer visibility. It does
not exercise publication or recall.

## Cutover gates

- Add a project-scope intake and an exact publication producer. Record the
  source support and exact expected head, and carry a stable Team operation
  ID through the Writer's commit. Retain the quote and withholding semantics.
- Bind authorization at execution and on read. A queued publication must
  pass a fresh audience, policy version and evidence check before it is
  eligible to return to a Room member.
- Separate durable intent from authority across the Team and QuoteMem
  transactions. An operation with an uncertain response must reconcile its
  original receipt before a replay. Evidence withdrawal must fail closed
  while its authority update is pending. A consumer only receives a
  revision whose scope, evidence and current head still agree.
- Cut over after migration and parity validation. The active Team store may
  keep membership, tasks, operation state and opaque cross-store references.
  A legacy reader belongs in the migration command. A rebuildable index
  cannot become a second content authority.
- Measure indexed candidate examination and refresh independently. The
  current Team selector is an oracle for replay comparisons. It walks all
  current, visible memory heads and is not the scalable production plan.
