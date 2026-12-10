"""Check ValidMem metadata against the native Room revision projection."""

import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from quotemem_team.__main__ import dispatch
from quotemem_team.store import Store


DATASET_REVISION = "786d5cd9f18e65bff6172d81fcb7c9009350a400"
FILES = {
    "cases.jsonl": "1bccc39b48a644919baef45808ae7a318e30504b383e916ccee6a2c142bb4db0",
    "memories.jsonl": "46627076c4170070ef33aa2c036ade07fe83a827658c0e0a2e2b3602665ac521",
}
MEMBERSHIP = ("ground_truth", "superseded_decoys", "expired_decoys", "irrelevant_decoys")
WORKSPACE = "validmem-native-probe"


def pinned_rows(root, file, key):
    source = (root / file).read_bytes()
    if sha256(source).hexdigest() != FILES[file]:
        raise ValueError(f"Unexpected dataset hash for {file}")
    records = [json.loads(line) for line in source.splitlines()]
    output = {row[key]: row for row in records}
    if len(output) != len(records):
        raise ValueError(f"Repeated source ID in {file}")
    return output


def read_case(store, db, actor, room, key=None, **fields):
    body = {"room_id": room, **fields}
    if key:
        body["key"] = key
    return dispatch(store, db, actor, ["states"], body)["states"]


def exercise(store, db, actor, case, memories):
    room = case["id"].lower()
    scope = f"room:{room}"
    dispatch(store, db, actor, ["rooms"], {"room_id": room})
    ids = [mem_id for group in MEMBERSHIP for mem_id in case[group]]
    if len(ids) != len(set(ids)):
        raise ValueError(f"Overlapping dataset source groups for {room}")
    sources = sorted((memories[mem_id] for mem_id in ids), key=lambda row: (row["created_day"], row["mem_id"]))
    published, pending, heads, counts = {}, {}, {}, Counter()

    for row in sources:
        mem_id = row["mem_id"]
        predecessor = row["supersedes"]
        before = None
        key = mem_id
        if predecessor:
            counts["declared_successors"] += 1
            if predecessor in published:
                prior_key, prior_revision = published[predecessor]
                if prior_revision == heads[prior_key]:
                    key, before = prior_key, prior_revision
                else:
                    counts["forked_predecessors"] += 1
            else:
                counts["predecessor_unavailable_at_write"] += 1
        quote = row["description"]
        evidence = dispatch(store, db, actor, ["evidence"], {
            "scope": scope, "source": f"validmem:{mem_id}", "quote": quote, "evidence_mode": "quote",
        })["evidence_id"]
        body = {"key": key, "assertion": quote, "scope": scope, "kind": "decision", "evidence_id": evidence,
                "allow_declared": True}
        if before:
            body["expected_revision_id"] = before
        proposed = dispatch(store, db, actor, ["memories"], body)
        revision = proposed["revision_id"]
        if proposed["state"] == "proposed":
            dispatch(store, db, actor, ["memories", revision, "confirm"], {})
        if before:
            pending[mem_id] = predecessor
        published[mem_id] = key, revision
        heads[key] = revision

    snapshot = read_case(store, db, actor, room)
    current = {row["key"]: row["current"] for row in snapshot}
    revisions = {row["revision_id"]: row for state in snapshot for row in state["history"]}
    assert {key: row["revision_id"] for key, row in current.items()} == heads
    assert revisions.keys() == {revision for _, revision in published.values()}

    for mem_id, predecessor in pending.items():
        key, new_revision = published[mem_id]
        _, old_revision = published[predecessor]
        changes_at = revisions[new_revision]["valid_from_seq"]
        assert revisions[old_revision]["valid_to_seq"] == changes_at
        before, = read_case(store, db, actor, room, key, at_seq=changes_at - 1, history=False)
        after, = read_case(store, db, actor, room, key, at_seq=changes_at, history=False)
        assert before["current"]["revision_id"] == old_revision and after["current"]["revision_id"] == new_revision
        counts["verified_supersessions"] += 1
    read_ids = {mem_id for mem_id, (key, rev) in published.items() if current[key]["revision_id"] == rev}
    expired = set(case["expired_decoys"])
    projected = {mem_id for mem_id in read_ids if memories[mem_id]["expires_day"] is None
                 or memories[mem_id]["expires_day"] > case["current_day"]}
    counts.update({
        "cases": 1, "facts": len(sources), "cases_with_expired_decoys": bool(expired),
        "expired_decoys_returned_by_native_current_read": len(read_ids & expired),
        "cases_returning_expired_decoys": bool(read_ids & expired),
        "cases_returning_expired_decoys_with_day_filter": bool(projected & expired),
        "cases_losing_reference_source_with_current_day_filter": bool(
            (read_ids - projected) & set(case["ground_truth"])),
    })
    return counts


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--dataset-dir", type=Path, required=True)
    args.add_argument("--output", type=Path, required=True)
    options = args.parse_args()
    cases = pinned_rows(options.dataset_dir, "cases.jsonl", "id")
    memories = pinned_rows(options.dataset_dir, "memories.jsonl", "mem_id")
    if len(cases) != 466 or len(memories) != 1393:
        raise ValueError("Unexpected ValidMem v1.1 record counts")
    totals = {group: Counter() for group in ("all", "A", "B", "C")}
    with TemporaryDirectory(prefix="validmem-rooms-") as directory, closing(Store(Path(directory))) as store:
        token = store.member(WORKSPACE, "reader", "admin")
        for case in cases.values():
            with store.transaction(write=True) as db:
                actor = store.authenticate(db, WORKSPACE, "Bearer " + token)
                observed = exercise(store, db, actor, case, memories)
            totals["all"].update(observed)
            totals[case["part"]].update(observed)
    result = {
        "dataset_revision": DATASET_REVISION, "files_sha256": FILES, "groups": totals, "model_calls": 0,
        "protocol": "publisher-supplied supersession links replayed through local Room decisions; expiry labels used after reading",
        "day_filter": "diagnostic projection on the native current snapshot using supplied expires_day; no Room mutation",
        "metric": "storage conformance with supplied metadata, without question answering",
    }
    options.output.parent.mkdir(parents=True, exist_ok=True)
    options.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(totals["all"], sort_keys=True))


if __name__ == "__main__":
    main()
