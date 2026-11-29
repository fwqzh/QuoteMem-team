# QuoteMem authority for Team rooms

## Source check

Before this cutover, the Team P4 service owned the full memory record in
its application SQLite store. `quotemem_bindings` verified exact upstream
evidence revisions.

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

## Cutover implementation

The Team storage adapter opens the QuoteMem-bundled HeavenBase workspace and
commits Team records through its backend transaction. Room intake produces
an exact authorized quote and commits its evidence dependency, revision,
postings and receipt in that transaction. Legacy edits compare the expected
revision against the current head. Project scope grants, policy versions and
evidence permissions are rechecked at commit. Reads check the current head
and its evidence, including transitive dependencies.

An intake with an uncertain response looks up its existing receipt by
operation ID before contacting the classifier again. Staff can migrate an
existing Team database as an offline snapshot, then start the service on the
new workspace. See [deployment](deployment.md) for the command and
[storage boundaries](storage-boundaries.md) for retrieval measurements.
