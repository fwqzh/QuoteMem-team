"""Explicit, resumable discovery over the caller's own shared Room imports."""

import json
import time
from uuid import uuid4

from . import decision_cues, decision_drafts as drafts, decision_semantics as ds
from .store import Problem, digest, encode

PAGE = 256
LEASE = 240
SCOPE = "workspace=? AND room_id=? AND principal=?"
IMPORTS = """
    SELECT i.start_seq, r.revision_id, r.session_id
    FROM room_intervals i JOIN room_messages r ON r.revision_id=i.revision_id
    JOIN versions v ON v.id=i.revision_id JOIN memories m ON m.id=v.memory_id
    WHERE m.workspace=? AND m.scope=? AND v.author=? AND i.end_seq IS NULL
"""


def _authorize(store, db, workspace, authorization, body):
    actor = store.authenticate(db, workspace, authorization)
    room = drafts._room(db, actor, body)
    if store.requires_intake(db, actor, "room:" + room):
        raise Problem(409, "room_intake_required")
    return actor, room


def _user(source):
    if not source:
        return False
    try:
        return json.loads(source["source"]).get("role") == "user"
    except (ValueError, AttributeError, TypeError):
        return False


def _read(store, db, actor, room, refs):
    return drafts._sources(store, db, actor, room, [{"sources": encode(list(refs))}])


def _page(store, db, actor, room, cursor):
    args = (actor["workspace"], "room:" + room, actor["principal"])
    rows = db.execute(IMPORTS + " AND i.start_seq>? ORDER BY i.start_seq LIMIT ?",
                      (*args, cursor, PAGE + 1)).fetchall()
    sources = _read(store, db, actor, room, [r["revision_id"] for r in rows[:PAGE]])
    targets, previous, scanned = [], {}, 0
    for row in rows[:PAGE]:
        ref, session = row["revision_id"], row["session_id"]
        cursor = row["start_seq"]
        scanned += 1
        prior = previous.get(session)
        previous[session] = ref
        source = sources.get(ref)
        if not _user(source) or not ds.eligible(source["quote"]) or decision_cues.extract_import(source["quote"]):
            continue
        if not session or not source["speaker"]:
            prior = None
        elif prior is None:
            last = db.execute(IMPORTS + " AND r.session_id=? AND i.start_seq<? ORDER BY i.start_seq DESC LIMIT 1",
                              (*args, session, cursor)).fetchone()
            if last:
                prior = last["revision_id"]
                sources.update(_read(store, db, actor, room, [prior]))
        other = sources.get(prior)
        if (not _user(other) or not other["speaker"] or other["speaker"] == source["speaker"]
                or ds.SECRET.search(other["quote"])):
            prior = None
        targets.append((ref, prior))
        if len(targets) == ds.BATCH:
            break
    windows = [(sources[ref]["quote"], sources[p]["quote"] if p else None) for ref, p in targets]
    return targets, windows, cursor, scanned, scanned < len(rows)


def run(store, workspace, authorization, body, model):
    if set(body) != {"room_id"}:
        raise Problem(422, "invalid_discovery_request")
    worker = uuid4().hex
    with store.transaction(write=True) as db:
        actor, room = _authorize(store, db, workspace, authorization, body)
        scope = drafts._owner(actor, room)
        db.execute("INSERT OR IGNORE INTO handoff_scans(workspace,room_id,principal) VALUES(?,?,?)", scope)
        scan = db.execute("SELECT * FROM handoff_scans WHERE " + SCOPE, scope).fetchone()
        if scan["worker"] and scan["lease_until"] > time.time():
            raise Problem(409, "discovery_busy")
        targets, windows, cursor, scanned, more = _page(store, db, actor, room, scan["through_seq"])
        db.execute("UPDATE handoff_scans SET worker=?,lease_until=? WHERE " + SCOPE,
                   (worker, time.time() + LEASE, *scope))

    # Never hold the workspace write lock during either provider round trip.
    try:
        found = model(windows) if windows else {}
        with store.transaction(write=True) as db:
            actor, room = _authorize(store, db, workspace, authorization, body)
            if scope != drafts._owner(actor, room) or not db.execute(
                "UPDATE handoff_scans SET through_seq=?,worker=NULL,lease_until=NULL WHERE " + SCOPE +
                " AND worker=? AND lease_until>?", (cursor, *scope, worker, time.time())
            ).rowcount:
                raise Problem(409, "discovery_expired")
            live = _read(store, db, actor, room, {r for pair in targets for r in pair if r})
            drafted = invalidated = 0
            for i, spec in found.items():
                ref, prior = targets[i]
                target, context = windows[i]
                refs = [ref, prior] if spec["kind"] == "consensus" else [ref]
                quotes = [target, context][:len(refs)]
                if any(r not in live or live[r]["quote"] != q for r, q in zip(refs, quotes)):
                    invalidated += 1
                    continue
                candidate = ds.render(spec, *quotes)
                if not ds.topic(target) and drafts._head(db, actor, room, candidate[0])["current"]:
                    # Only an explicit topic can replace a previous decision.
                    invalidated += 1
                    continue
                metadata = {**spec, "source_digest": digest(quotes)}
                if drafts._enqueue(db, actor, room, candidate, refs, spec=metadata):
                    drafted += 1
            return {"room_id": room, "scanned": scanned, "evaluated": len(windows),
                    "drafted": drafted, "invalidated": invalidated, "has_more": more}
    except BaseException:
        with store.transaction(write=True) as db:
            db.execute("UPDATE handoff_scans SET worker=NULL,lease_until=NULL WHERE " + SCOPE +
                       " AND worker=?", (*scope, worker))
        raise
