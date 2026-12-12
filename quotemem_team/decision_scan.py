"""Explicit, resumable discovery over the caller's own shared Room imports."""

import json
import time
from uuid import uuid4

from . import decision_changes, decision_cues, decision_drafts as drafts, decision_semantics as ds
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


def _changes_page(store, db, actor, room, cursor):
    args = (actor["workspace"], "room:" + room, actor["principal"])
    rows = db.execute(IMPORTS + " AND i.start_seq>? ORDER BY i.start_seq LIMIT ?",
                      (*args, cursor, PAGE + 1)).fetchall()
    sources = _read(store, db, actor, room, [r["revision_id"] for r in rows[:PAGE]])
    targets, windows, scanned = [], [], 0
    histories = {}
    for row in rows[:PAGE]:
        ref, session = row["revision_id"], row["session_id"]
        scanned += 1
        cursor = row["start_seq"]
        source = sources.get(ref)
        if not session or not _user(source) or ds.SECRET.search(source["quote"]):
            continue
        text = source["quote"]
        if decision_changes.eligible(text):
            if session not in histories:
                history = histories[session] = decision_changes.History()
                before = db.execute(IMPORTS + " AND r.session_id=? AND i.start_seq<? "
                                    "ORDER BY i.start_seq DESC LIMIT ?",
                                    (*args, session, cursor, decision_changes.HISTORY)).fetchall()
                refs = [r["revision_id"] for r in reversed(before)]
                sources.update(_read(store, db, actor, room, refs))
                for old in refs:
                    item = sources.get(old)
                    if _user(item) and not ds.SECRET.search(item["quote"]):
                        history.add(old, item["quote"])
            priors = histories[session].search(text)
            if priors:
                targets.append((ref, priors))
                windows.append((text, [sources[p]["quote"] for p in priors]))
            if len(targets) == decision_changes.BATCH or len(histories) == decision_changes.BATCH:
                break
        if session in histories:
            histories[session].add(ref, text)
    return targets, windows, cursor, scanned, scanned < len(rows)


def run(store, workspace, authorization, body, model, *, changes=False):
    if set(body) != {"room_id"}:
        raise Problem(422, "invalid_discovery_request")
    worker = uuid4().hex
    table = "handoff_change_scans" if changes else "handoff_scans"
    with store.transaction(write=True) as db:
        actor, room = _authorize(store, db, workspace, authorization, body)
        scope = drafts._owner(actor, room)
        db.execute(f"INSERT OR IGNORE INTO {table}(workspace,room_id,principal) VALUES(?,?,?)", scope)
        scan = db.execute(f"SELECT * FROM {table} WHERE " + SCOPE, scope).fetchone()
        if scan["worker"] and scan["lease_until"] > time.time():
            raise Problem(409, "discovery_busy")
        db.execute(f"UPDATE {table} SET worker=?,lease_until=? WHERE " + SCOPE,
                   (worker, time.time() + LEASE, *scope))

    # Never hold the workspace write lock during either provider round trip.
    try:
        with store.transaction() as db:
            actor, room = _authorize(store, db, workspace, authorization, body)
            if scope != drafts._owner(actor, room):
                raise Problem(409, "discovery_expired")
            page = _changes_page if changes else _page
            targets, windows, cursor, scanned, more = page(store, db, actor, room, scan["through_seq"])
        if changes and windows:
            found = decision_changes.compare(model, windows)
        else:
            found = model(windows) if windows else {}
        with store.transaction(write=True) as db:
            actor, room = _authorize(store, db, workspace, authorization, body)
            if scope != drafts._owner(actor, room) or not db.execute(
                f"UPDATE {table} SET through_seq=?,worker=NULL,lease_until=NULL WHERE " + SCOPE +
                " AND worker=? AND lease_until>?", (cursor, *scope, worker, time.time())
            ).rowcount:
                raise Problem(409, "discovery_expired")
            refs_to_check = {target for target, _ in targets}
            for _, prior in targets:
                if prior:
                    refs_to_check.update(prior if changes else [prior])
            live = _read(store, db, actor, room, refs_to_check)
            drafted = invalidated = 0
            # Import order matters even when the model shuffles the items.
            for i, spec in sorted(found.items()):
                ref, prior = targets[i]
                target, context = windows[i]
                if changes:
                    spec = spec.copy()
                    pos = spec.pop("prior_index")
                    prior, context = prior[pos], context[pos]
                refs = [ref, prior] if changes or spec["kind"] == "consensus" else [ref]
                quotes = [target, context][:len(refs)]
                if any(r not in live or live[r]["quote"] != q for r, q in zip(refs, quotes)):
                    invalidated += 1
                    continue
                if changes:
                    if spec["status"] == "adopted":
                        for draft, source, quote in drafts.objections(store, db, actor, room, ref, prior):
                            refs.append(source)
                            quotes.append(quote)
                            spec.setdefault("objections", []).append(draft)
                    candidate = drafts.transition_candidate(db, actor, room, refs, spec, quotes)
                else:
                    candidate = ds.render(spec, *quotes)
                if not changes and not ds.topic(target) and drafts._head(db, actor, room, candidate[0])["current"]:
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
            db.execute(f"UPDATE {table} SET worker=NULL,lease_until=NULL WHERE " + SCOPE +
                       " AND worker=?", (*scope, worker))
        raise
