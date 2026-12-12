"""Durable Room intervals and optional, unverified chat speaker labels."""

import json
import re


MIGRATION = """
CREATE TABLE IF NOT EXISTS room_intervals(
    revision_id TEXT NOT NULL REFERENCES versions(id),
    start_seq INTEGER PRIMARY KEY, end_seq INTEGER
);
CREATE INDEX IF NOT EXISTS room_interval_revision ON room_intervals(revision_id,start_seq);
INSERT OR IGNORE INTO room_intervals(revision_id,start_seq,end_seq)
SELECT ref,start_seq,end_seq FROM (
    SELECT h.next_revision AS ref,h.seq AS start_seq,
           lead(h.seq) OVER (PARTITION BY v.memory_id ORDER BY h.seq) AS end_seq
    FROM memory_event_heads h JOIN versions v ON v.id=coalesce(h.next_revision,h.previous_revision)
    JOIN memories m ON m.id=v.memory_id WHERE m.scope LIKE 'room:%'
) WHERE ref IS NOT NULL;
CREATE TRIGGER IF NOT EXISTS room_interval_head AFTER INSERT ON memory_event_heads
WHEN EXISTS(SELECT 1 FROM workspace_events WHERE seq=new.seq AND scope LIKE 'room:%') BEGIN
    UPDATE room_intervals SET end_seq=new.seq WHERE revision_id=new.previous_revision AND end_seq IS NULL;
    INSERT INTO room_intervals(revision_id,start_seq)
        SELECT new.next_revision,new.seq WHERE new.next_revision IS NOT NULL;
END;
CREATE TABLE IF NOT EXISTS room_messages(
    revision_id TEXT PRIMARY KEY REFERENCES versions(id), speaker TEXT, session_id TEXT
);
CREATE INDEX IF NOT EXISTS room_messages_speaker ON room_messages(speaker,revision_id);
CREATE INDEX IF NOT EXISTS room_messages_session ON room_messages(session_id,revision_id);
"""


def register_message(db, revision, speaker, session):
    db.execute("INSERT INTO room_messages VALUES (?,?,?)", (revision, speaker, session))


def backfill(db):
    """Older compatibility imports kept the attribution only in their source JSON."""
    from . import memory_index
    from .search import searchable

    records = db.execute(
        "SELECT v.id,m.current,m.key,e.source FROM memories m JOIN versions v ON v.memory_id=m.id "
        "JOIN evidence e ON e.id=v.evidence_id WHERE m.scope LIKE 'room:%' AND m.key LIKE 'compat-%' "
        "AND e.evidence_mode='quote' AND v.state='confirmed' AND e.withdrawn=0 "
        "AND NOT EXISTS(SELECT 1 FROM room_messages r WHERE r.revision_id=v.id)")
    changed = False
    for row in records:
        if not re.fullmatch(r"compat-[a-f0-9]{64}", row["key"]):
            continue
        try:
            metadata = json.loads(row["source"])
        except (ValueError, RecursionError):
            continue
        if not isinstance(metadata, dict) or set(metadata) != {"session", "ordinal", "role", "speaker", "timestamp"}:
            continue
        speaker, session = metadata["speaker"], metadata["session"]
        if not all(value is None or isinstance(value, str) for value in (speaker, session)):
            continue
        register_message(db, row["id"], speaker, session)
        if row["current"] == row["id"]:
            db.execute("DELETE FROM memory_postings WHERE revision_id=?", (row["id"],))
            memory_index.post_head(db, row["id"])
            changed = True
    for row in db.execute(memory_index.HEAD + " WHERE v.kind='decision' AND "
                          "(instr(v.assertion, ':') OR instr(v.assertion, '：'))"):
        if searchable(row["assertion"], row["kind"]) != row["assertion"]:
            db.execute("DELETE FROM memory_postings WHERE revision_id=?", (row["revision_id"],))
            memory_index.post_head(db, row["revision_id"])
            changed = True
    if changed:
        db.execute("DELETE FROM context_checks")
        db.execute("UPDATE context_rank_limits SET cutoff='null'")


def states(db, actor, body, *, revisions=None, recent_decisions=False):
    """Read visible decisions as of a sequence, keeping speaker labels separate from credentials."""
    from . import handoff, rooms, sharing
    from .store import INACCESSIBLE_REVISIONS, Problem, text
    from .visibility import scoped, visible_sql

    room = rooms.room_id(body.get("room_id"))
    rooms.require_member(db, actor, room)
    selected = body.get("keys")
    if body.get("key") is not None:
        if selected is not None:
            raise Problem(422, "invalid_state_keys")
        selected = [body["key"]]
    if selected is not None:
        if not isinstance(selected, list) or not 1 <= len(selected) <= 20:
            raise Problem(422, "invalid_state_keys")
        selected = list(dict.fromkeys(text(key, 120) for key in selected))
    at, limit, history = body.get("at_seq"), body.get("limit", 100), body.get("history", True)
    if at is not None and (type(at) is not int or not 0 <= at < 2**63):
        raise Problem(422, "invalid_sequence")
    if type(limit) is not int or not 1 <= limit <= 500:
        raise Problem(422, "invalid_limit")
    if type(history) is not bool:
        raise Problem(422, "invalid_history_flag")
    filters = {name: text(body[name], 1024 if name != "principal" else 120)
               for name in ("speaker", "session_id", "principal") if body.get(name) is not None}
    if "principal" in filters and ("speaker" in filters or "session_id" in filters):
        raise Problem(422, "ambiguous_attribution")
    args = {**scoped(actor), **filters, "scope": f"room:{room}", "at": at, "limit": limit}
    clauses = ["m.workspace=:workspace", "m.scope=:scope", visible_sql("m"),
               "v.state='confirmed'", "v.id NOT IN (SELECT id FROM invalid)"]
    if recent_decisions:
        clauses.append("v.kind='decision'")
    if selected:
        args["keys"] = json.dumps(selected)
        clauses.append("m.key IN (SELECT value FROM json_each(:keys))")
    if revisions is not None:
        args["revisions"] = json.dumps(revisions)
        clauses.append("v.id IN (SELECT value FROM json_each(:revisions))")
    if at is not None:
        # A pre-upgrade event lost to compaction has no reliable logical start.
        clauses.append("i.start_seq<=:at")
    if "principal" in filters:
        clauses.append("v.author=:principal AND r.revision_id IS NULL")
    if "speaker" in filters:
        clauses.append("r.speaker=:speaker")
    if "session_id" in filters:
        clauses.append("r.session_id=:session_id")
    active = "v.id=m.current" if at is None else "(i.end_seq IS NULL OR i.end_seq>:at)"
    # A replaced prerequisite retires its dependent decision. Historical
    # snapshots still consult the prerequisite's own validity interval.
    parent_expired = ("pv.id IS NOT pm.current" if at is None else
                      "(pi.start_seq>:at OR pi.end_seq<=:at OR (pi.start_seq IS NULL AND pv.id IS NOT pm.current))")
    expired = (", expired(id) AS (SELECT d.child FROM version_dependencies d "
               "JOIN versions pv ON pv.id=d.parent JOIN memories pm ON pm.id=pv.memory_id "
               "LEFT JOIN room_intervals pi ON pi.revision_id=pv.id AND pi.start_seq=("
               "SELECT max(t.start_seq) FROM room_intervals t WHERE t.revision_id=pv.id "
               "AND (:at IS NULL OR t.start_seq<=:at)) "
               "WHERE pm.workspace=:workspace AND " + parent_expired +
               " UNION SELECT d.child FROM version_dependencies d JOIN expired p ON p.id=d.parent)")
    current = "(" + active + " AND v.id NOT IN (SELECT id FROM expired))"
    # Paginate after filtering. An unrelated earlier key must not displace the requested speaker.
    relation = (" FROM memories m JOIN versions v ON v.memory_id=m.id "
                "LEFT JOIN room_intervals i ON i.revision_id=v.id AND i.start_seq=("
                "SELECT max(t.start_seq) FROM room_intervals t WHERE t.revision_id=v.id "
                "AND (:at IS NULL OR t.start_seq<=:at)) "
                "LEFT JOIN room_messages r ON r.revision_id=v.id WHERE " + " AND ".join(clauses))
    keys = "SELECT DISTINCT m.key" + relation
    if not filters and not selected:
        keys += " AND " + current
    if not history and not filters:
        relation += " AND " + current
    order = " GROUP BY m.key ORDER BY max(i.start_seq) DESC,m.key" if recent_decisions else " ORDER BY m.key"
    query = (INACCESSIBLE_REVISIONS + expired + ", requested AS (" + keys + order + " LIMIT :limit), "
             "visible AS (SELECT v.id,v.assertion,v.author,v.kind,v.evidence_id,m.key,i.start_seq,i.end_seq,"
             "r.revision_id AS imported,r.speaker,r.session_id," + current + " AS active" + relation +
             " AND m.key IN (SELECT key FROM requested)) "
             "SELECT x.*,e.source,e.evidence_mode,CASE WHEN e.evidence_mode='quote' THEN e.quote END AS quote,"
             "CASE WHEN x.kind='decision' THEN EXISTS(SELECT 1 FROM handoff_drafts hd "
             "WHERE hd.revision_id=x.id AND hd.state='confirmed') END AS draft_reviewed "
             "FROM visible x JOIN evidence e ON e.id=x.evidence_id "
             "ORDER BY x.key,x.start_seq DESC,x.id DESC")
    entries, revisions = {}, {}
    for row in db.execute(query, args):
        entry = entries.setdefault(row["key"], {"key": row["key"], "current": None})
        if filters and not history and entry["current"]:
            continue
        evidence = {"id": row["evidence_id"], "evidence_mode": row["evidence_mode"]}
        if row["evidence_mode"] != "attestation":
            evidence["source"] = row["source"]
        if row["quote"] is not None:
            evidence["quote"] = row["quote"]
        item = {"revision_id": row["id"], "kind": row["kind"], "state": "confirmed",
                "author": row["author"], "assertion": row["assertion"], "evidence": evidence,
                "valid_from_seq": row["start_seq"], "valid_to_seq": row["end_seq"],
                "current": bool(row["active"]), "dependencies": []}
        if at is not None and row["end_seq"] is not None and row["end_seq"] > at:
            item["valid_to_seq"] = None
        if row["imported"]:
            item.update(speaker=row["speaker"], session_id=row["session_id"], recorded_by=row["author"])
        roles = handoff.assignment(row["kind"], row["assertion"], row["quote"], reviewed=row["draft_reviewed"])
        if roles:
            item["responsibility"] = roles
        if (row["active"] and not filters) or (filters and entry["current"] is None):
            entry["current"] = item
        if history:
            entry.setdefault("history", []).append(item)
        revisions[row["id"]] = item
    if revisions:
        args["ids"] = json.dumps(list(revisions))
        for child, parent in db.execute(
                "SELECT d.child,d.parent FROM version_dependencies d "
                "JOIN versions pv ON pv.id=d.parent JOIN memories pm ON pm.id=pv.memory_id "
                "WHERE d.child IN (SELECT value FROM json_each(:ids)) AND pm.workspace=:workspace "
                "AND " + visible_sql("pm") + " AND " + sharing.revision_acl("pv") + " ORDER BY d.parent", args):
            revisions[child]["dependencies"].append(parent)
    return {"room_id": room, "at_seq": at, "principal": filters.get("principal"),
            **filters, "states": list(entries.values())}
