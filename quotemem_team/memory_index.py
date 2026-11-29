"""Rebuildable lexical postings keyed by authorization partition."""

import json

from .search import terms
from .visibility import MAINTAINER_SUFFIX, role_scope

MIGRATION = """
CREATE TABLE memory_postings(
    workspace TEXT NOT NULL, scope TEXT NOT NULL, owner TEXT NOT NULL,
    term TEXT NOT NULL, revision_id TEXT NOT NULL REFERENCES versions(id),
    PRIMARY KEY(workspace,scope,owner,term,revision_id)
) WITHOUT ROWID;
CREATE INDEX memory_postings_revision ON memory_postings(revision_id);
CREATE TABLE context_room_filters(
    context_id TEXT PRIMARY KEY REFERENCES contexts(id) ON DELETE CASCADE, room_id TEXT NOT NULL
);
"""

HEAD = """SELECT m.workspace,m.scope,m.owner,m.key,v.id AS revision_id,v.assertion,v.kind
          FROM memories m JOIN versions v ON v.id=m.current"""

# Visibility is applied at the partition seek. The caller additionally checks
# current heads, revision lineage and evidence on each candidate.
MATCHES = """
candidates(id) AS MATERIALIZED (
    SELECT p.revision_id
    FROM json_each(:partitions) audience CROSS JOIN json_each(:lookups) token
    CROSS JOIN memory_postings p
    WHERE p.workspace=:workspace AND p.scope=json_extract(audience.value,'$[0]')
      AND p.owner=json_extract(audience.value,'$[1]') AND p.term=token.value
    GROUP BY p.revision_id
)
"""


def _post(db, row):
    keys = {"text:" + value for value in terms(f"{row['key']} {row['assertion']}")}
    if row["scope"] == "team":
        keys.add("key:" + row["key"])
    if row["kind"] == "decision" and row["scope"] != "private":
        keys.add("decision")
    db.executemany(
        "INSERT INTO memory_postings VALUES (?,?,?,?,?)",
        [(row["workspace"], row["scope"], row["owner"], key, row["revision_id"]) for key in sorted(keys)],
    )


def replace_head(db, memory_id, revision, *, current_only=None):
    row = db.execute("SELECT current FROM memories WHERE id=?", (memory_id,)).fetchone()
    previous = row[0]
    if (current_only is not None and previous != current_only) or previous == revision:
        return
    db.execute("UPDATE memories SET current=? WHERE id=?", (revision, memory_id))
    if previous is not None:
        db.execute("DELETE FROM memory_postings WHERE revision_id=?", (previous,))
    if revision is not None:
        _post(db, db.execute(HEAD + " WHERE m.id=?", (memory_id,)).fetchone())


def rebuild(db):
    db.execute("DELETE FROM memory_postings")
    for row in db.execute(HEAD):
        _post(db, row)


def partitions(db, actor, room, shared_only):
    from .rooms import require_member

    if room is not None:
        role = require_member(db, actor, room)
        result = [(f"room:{room}", "")]
        if role == "maintainer":
            result.append((f"room:{room}{MAINTAINER_SUFFIX}", ""))
        return result
    result = [("team", ""), (role_scope(actor), "")]
    if not shared_only:
        result.append(("private", actor["principal"]))
    for row in db.execute("SELECT room_id,role FROM room_members WHERE workspace=? AND principal=?",
                          (actor["workspace"], actor["principal"])):
        result.append((f"room:{row[0]}", ""))
        if row[1] == "maintainer":
            result.append((f"room:{row[0]}{MAINTAINER_SUFFIX}", ""))
    return sorted(set(result))


def search_args(db, actor, room, query_terms, required_keys, shared_only):
    lookups = {"text:" + value for value in query_terms}
    if room is None:
        lookups.update("key:" + value for value in required_keys)
    if shared_only and room is None:
        lookups.add("decision")
    return {"partitions": json.dumps(partitions(db, actor, room, shared_only)), "lookups": json.dumps(sorted(lookups))}
