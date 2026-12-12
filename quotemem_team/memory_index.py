"""Rebuildable lexical postings keyed by authorization partition."""

import json

from .search import searchable, terms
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

COVERAGE_MIGRATION = """
CREATE TABLE memory_index_coverage(
    workspace TEXT PRIMARY KEY, authority_seq INTEGER NOT NULL, indexed_through INTEGER,
    CHECK(indexed_through IS NULL OR indexed_through <= authority_seq)
);
CREATE TRIGGER journal_memory_index_coverage AFTER INSERT ON workspace_events
WHEN new.kind IN ('memory','room_created') BEGIN
    INSERT INTO memory_index_coverage VALUES(new.workspace,
        CASE WHEN new.kind='memory' THEN new.seq ELSE 0 END,
        CASE WHEN new.kind='room_created' THEN 0 END)
    ON CONFLICT(workspace) DO UPDATE SET authority_seq=new.seq WHERE new.kind='memory';
END;
"""

INITIAL_COVERAGE = """
INSERT OR IGNORE INTO memory_index_coverage(workspace,authority_seq)
SELECT m.workspace, max(
    coalesce((SELECT max(seq) FROM workspace_events WHERE workspace=m.workspace AND kind='memory'),0),
    coalesce((SELECT compacted_through FROM journal_floors WHERE workspace=m.workspace),0)
) FROM (SELECT DISTINCT workspace FROM members) m
"""

HEAD = """SELECT m.workspace,m.scope,m.owner,m.key,v.id AS revision_id,v.assertion,v.kind,
                 r.speaker,r.session_id
          FROM memories m JOIN versions v ON v.id=m.current
          LEFT JOIN room_messages r ON r.revision_id=v.id"""

# Visibility is applied at the partition seek. The caller additionally checks
# current heads, revision lineage and evidence on each candidate.
POSTING_HITS = """
    SELECT p.revision_id, sum(substr(p.term,1,5)='text:') AS relevance
    FROM json_each(:partitions) audience CROSS JOIN json_each(:lookups) token
    CROSS JOIN memory_postings p
    WHERE p.workspace=:workspace AND p.scope=json_extract(audience.value,'$[0]')
      AND p.owner=json_extract(audience.value,'$[1]') AND p.term=token.value
    GROUP BY p.revision_id
"""

MATCHES = "candidates(id,relevance) AS MATERIALIZED (" + POSTING_HITS + ")"

HYBRID_MATCHES = "keyword_hits(id,relevance) AS MATERIALIZED (" + POSTING_HITS + """),
candidates(id) AS MATERIALIZED (
    SELECT id FROM keyword_hits
    UNION
    SELECT revision_id FROM room_memory_vectors
    WHERE workspace=:workspace AND room_id=:semantic_room AND space=:semantic_space
)
"""

AUTHORITY_HEADS = """
candidates(id) AS MATERIALIZED (
    SELECT m.current FROM json_each(:partitions) audience CROSS JOIN memories m
    WHERE m.workspace=:workspace AND m.scope=json_extract(audience.value,'$[0]')
      AND m.owner=json_extract(audience.value,'$[1]') AND m.current IS NOT NULL
)
"""


def coverage(db, workspace):
    row = db.execute("SELECT authority_seq,indexed_through FROM memory_index_coverage WHERE workspace=?",
                     (workspace,)).fetchone()
    authority, indexed = (row[0], row[1]) if row is not None else (0, None)
    return {"authority_seq": authority, "indexed_through": indexed, "ready": indexed == authority}


def _post(db, row):
    body = searchable(row["assertion"], row["kind"], row["speaker"], row["session_id"])
    keys = {"text:" + value for value in terms(f"{row['key']} {body}")}
    if row["scope"] == "team":
        keys.add("key:" + row["key"])
    if row["kind"] == "decision" and row["scope"] != "private":
        keys.add("decision")
    db.executemany(
        "INSERT INTO memory_postings VALUES (?,?,?,?,?)",
        [(row["workspace"], row["scope"], row["owner"], key, row["revision_id"]) for key in sorted(keys)],
    )


def post_head(db, revision):
    _post(db, db.execute(HEAD + " WHERE v.id=?", (revision,)).fetchone())


def replace_head(db, memory_id, revision, *, current_only=None):
    row = db.execute("SELECT current,workspace FROM memories WHERE id=?", (memory_id,)).fetchone()
    previous, workspace = row[0], row[1]
    if (current_only is not None and previous != current_only) or previous == revision:
        return
    ready = coverage(db, workspace)["ready"]
    db.execute("UPDATE memories SET current=? WHERE id=?", (revision, memory_id))
    if previous is not None:
        db.execute("DELETE FROM memory_postings WHERE revision_id=?", (previous,))
        db.execute("DELETE FROM room_memory_vectors WHERE revision_id=?", (previous,))
    if revision is not None:
        post_head(db, revision)
    if ready:
        db.execute("UPDATE memory_index_coverage SET indexed_through=authority_seq WHERE workspace=?", (workspace,))


def rebuild(db, workspace=None):
    where, args = (" WHERE workspace=?", (workspace,)) if workspace is not None else ("", ())
    db.execute("DELETE FROM memory_postings" + where, args)
    for row in db.execute(HEAD + where, args):
        _post(db, row)


def rebuild_projection(db, workspace=None):
    rebuild(db, workspace)
    where, args = (" WHERE workspace=?", (workspace,)) if workspace is not None else ("", ())
    db.execute(INITIAL_COVERAGE + where, args)
    db.execute("UPDATE memory_index_coverage SET indexed_through=authority_seq" + where, args)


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
