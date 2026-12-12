"""Owner-only suggestions. Resolve the original evidence again on every review."""

import json
from uuid import uuid4

from . import decision_cues, rooms
from .store import Problem, digest, encode, text


def _room(db, actor, body):
    room = rooms.room_id(body.get("room_id"))
    rooms.require_member(db, actor, room)
    return room


def _owner(actor, room):
    return actor["workspace"], room, actor["principal"]


def _head(db, actor, room, key):
    row = db.execute("SELECT m.head_epoch,m.current,v.kind,v.author FROM memories m "
                     "LEFT JOIN versions v ON v.id=m.current "
                     "WHERE m.workspace=? AND m.scope=? AND m.owner='' AND m.key=?",
                     (actor["workspace"], "room:" + room, key)).fetchone()
    return row or {"head_epoch": 0, "current": None}


def _fingerprint(key, record, refs, private_text, baseline, spec):
    payload = [key, record, refs, private_text, baseline]
    if spec is not None:
        payload.append(spec)
    return digest(payload)


def _enqueue(db, actor, room, candidate, refs, private_text=None, *, spec=None):
    key, record, _ = candidate
    if key.startswith("compat-"):
        return None
    baseline = _head(db, actor, room, key)["head_epoch"]
    fingerprint = _fingerprint(key, record, refs, private_text, baseline, spec)
    owner = _owner(actor, room)
    db.execute("INSERT INTO handoff_drafts(id,workspace,room_id,principal,sources,private_text,"
               "fingerprint,base_epoch,state) VALUES(?,?,?,?,?,?,?,?,'pending') "
               "ON CONFLICT(workspace,room_id,principal,fingerprint) DO NOTHING",
               (uuid4().hex, *owner, encode(refs), private_text, fingerprint, baseline))
    row = db.execute("SELECT id FROM handoff_drafts WHERE workspace=? AND room_id=? AND principal=? "
                     "AND fingerprint=? AND state='pending'", (*owner, fingerprint)).fetchone()
    if row and spec is not None:
        db.execute("INSERT OR IGNORE INTO handoff_semantics VALUES(?,?)", (row[0], encode(spec)))
    return row[0] if row else None


def discover_import(db, actor, room, messages):
    """Only contiguous user turns from the same /add request can supply additional facts."""
    for i, (ref, content) in enumerate(messages):
        if ref is None:
            continue
        following = []
        for other, reply in messages[i + 1:i + 6]:
            if other is None:
                break
            following.append(reply)
        candidate = decision_cues.extract_import(content, following)
        if candidate:
            refs = [item[0] for item in messages[i:i + 1 + candidate[2]]]
            _enqueue(db, actor, room, candidate, refs)


def capture(store, db, actor, body):
    """An explicitly enabled host can submit one user message for private review."""
    room = _room(db, actor, body)
    if store.requires_intake(db, actor, "room:" + room):
        raise Problem(409, "room_intake_required")
    message = text(body.get("text"), 1000).strip()
    if body.get("natural") is True:
        from .decision_policy import candidate as natural

        return capture_candidate(db, actor, room, message, natural(message), {"kind": "rule"})
    candidate = decision_cues.extract(message)
    draft = _enqueue(db, actor, room, candidate, [], message) if candidate else None
    return {"room_id": room, "draft_id": draft}


def capture_candidate(db, actor, room, message, candidate, spec):
    if not candidate:
        return {"room_id": room, "draft_id": None, "state": "unmatched"}
    key, record, _ = candidate
    head = _head(db, actor, room, key)
    if head["current"] and db.execute("SELECT 1 FROM versions WHERE id=? AND assertion=? AND kind='decision'",
                                      (head["current"], record)).fetchone():
        return {"room_id": room, "draft_id": None, "state": "unchanged"}
    draft = _enqueue(db, actor, room, candidate, [], message, spec=spec)
    return {"room_id": room, "draft_id": draft, "state": "pending" if draft else "dismissed"}


def _sources(store, db, actor, room, drafts):
    # One permission and lineage check for an entire page. Imports never copy
    # the source text into the queue. A removed source invalidates the preview.
    from .visibility import scoped

    refs = {ref for draft in drafts for ref in json.loads(draft["sources"])}
    if not refs:
        return {}
    args = {**scoped(actor), "ids": encode(sorted(refs)), "partitions": encode([["room:" + room, ""]])}
    return {row["revision_id"]: row for row in store.context_rows(
        db, args, "candidates(id) AS (SELECT value FROM json_each(:ids))"
    ) if row["imported"] and row["recorded_by"] == actor["principal"] and row["quote"] == row["assertion"]}


def objections(store, db, actor, room, newer, older):
    """At most two outstanding objections to the exact old message, before this replacement."""
    rows = db.execute(
        "SELECT hd.id, hd.sources, hs.spec FROM handoff_drafts hd "
        "JOIN handoff_semantics hs ON hd.id=hs.draft_id "
        "JOIN room_intervals mid ON mid.revision_id=json_extract(hd.sources,'$[0]') AND mid.end_seq IS NULL "
        "JOIN room_intervals a ON a.revision_id=? AND a.end_seq IS NULL "
        "JOIN room_intervals b ON b.revision_id=? AND b.end_seq IS NULL "
        "WHERE hd.workspace=? AND hd.room_id=? AND hd.principal=? AND hd.state='pending' "
        "AND json_extract(hd.sources,'$[1]')=? AND json_extract(hs.spec,'$.status')='objected' "
        "AND mid.start_seq>a.start_seq AND mid.start_seq<b.start_seq ORDER BY mid.start_seq DESC LIMIT 2",
        (older, newer, *_owner(actor, room), older)).fetchall()
    visible = _sources(store, db, actor, room, rows)
    for row in reversed(rows):
        refs = json.loads(row["sources"])
        if (all(ref in visible for ref in refs)
                and json.loads(row["spec"])["source_digest"] == digest([visible[ref]["quote"] for ref in refs])):
            yield row["id"], refs[0], visible[refs[0]]["quote"]


def transition_candidate(db, actor, room, refs, spec, quotes):
    """Bind to the exact source of a reviewed decision, never a model-supplied key."""
    from .decision_semantics import render, topic

    key, record, _ = render(spec, *quotes[:2])
    tag = topic(quotes[0])
    previous = db.execute(
        "SELECT m.key FROM handoff_drafts hd JOIN memories m ON m.current=hd.revision_id "
        "WHERE hd.workspace=? AND hd.room_id=? AND hd.principal=? AND hd.state='confirmed' "
        "AND m.workspace=hd.workspace AND m.scope='room:' || hd.room_id "
        "AND json_extract(hd.sources,'$[0]')=? LIMIT 2", (*_owner(actor, room), refs[1])
    ).fetchall()
    if len(previous) == 1 and (not tag or previous[0]["key"] == tag):
        key = previous[0]["key"]
    else:
        # No approval button without a unique link to the current reviewed plan.
        spec["unlinked"] = True
    if spec["status"] != "adopted":
        label = "异议" if spec["status"] == "objected" else "提议"
        record = record.replace("决定：", label + "：", 1)
    return key, record, 1 + len(spec.get("objections", []))


def _preview(db, actor, room, draft, sources):
    refs = json.loads(draft["sources"])
    if any(ref not in sources for ref in refs):
        raise Problem(409, "draft_evidence_changed")
    if refs:
        support = [{"revision_id": ref, "speaker": sources[ref]["speaker"],
                    "session_id": sources[ref]["session_id"], "quote": sources[ref]["quote"]} for ref in refs]
    else:
        support = [{"quote": draft["private_text"]}]
    semantic = db.execute("SELECT spec FROM handoff_semantics WHERE draft_id=?", (draft["id"],)).fetchone()
    spec = json.loads(semantic[0]) if semantic else None
    lesson = bool(spec and spec["kind"] == "lesson")
    if lesson:
        from .auto_lessons import candidate as lesson_candidate

        candidate = lesson_candidate(draft["private_text"])
    elif spec and spec["kind"] in ("rule", "live"):
        from .decision_policy import candidate as natural, model_candidate

        candidate = (natural(draft["private_text"]) if spec["kind"] == "rule"
                     else model_candidate(draft["private_text"], spec["spans"]))
    elif semantic:
        from .decision_semantics import render

        quotes = [s["quote"] for s in support]
        if not refs or digest(quotes) != spec["source_digest"]:
            raise Problem(409, "draft_evidence_changed")
        if spec["kind"] == "transition":
            for ref in spec.get("objections", []):
                if not db.execute("SELECT 1 FROM handoff_drafts WHERE id=? AND state='pending'", (ref,)).fetchone():
                    raise Problem(409, "draft_evidence_changed")
            candidate = transition_candidate(db, actor, room, refs, spec, quotes)
        else:
            candidate = render(spec, *quotes)
    else:
        extractor = decision_cues.extract_import if refs else decision_cues.extract
        candidate = extractor(support[0]["quote"], [s["quote"] for s in support[1:]])
    if not candidate:
        raise Problem(409, "draft_evidence_changed")
    key, record, used = candidate
    if (used + 1 != len(support) or draft["fingerprint"] !=
            _fingerprint(key, record, refs, draft["private_text"], draft["base_epoch"], spec)):
        raise Problem(409, "draft_evidence_changed")
    head = _head(db, actor, room, key)
    if head["head_epoch"] != draft["base_epoch"]:
        raise Problem(409, "revision_conflict")
    details = {}
    can_replace = not head["current"] or head["author"] == actor["principal"] or actor["role"] == "admin"
    if lesson:
        if head["current"] and (head["kind"] != "observation" or not db.execute(
                "SELECT 1 FROM lesson_specs WHERE revision_id=?", (head["current"],)).fetchone()):
            raise Problem(409, "replacement_denied")
        details = {"lesson_reason": spec["reason"], "review_only": not can_replace}
    elif spec and spec["kind"] in ("rule", "live") and head["current"] and head["kind"] == "decision":
        details = {"review_only": not can_replace}
    elif head["current"] and (head["kind"] != "decision" or not can_replace):
        raise Problem(409, "replacement_denied")
    if spec and spec["kind"] == "transition":
        details = {"change_status": spec["status"], "before": quotes[1][slice(*spec["before"])],
                   "after": quotes[0][slice(*spec["decision"])],
                   "objections": support[2:],
                   "review_only": spec["status"] != "adopted" or bool(spec.get("unlinked"))}
    return {"draft_id": draft["id"], "key": key, "record": record, "sources": support, **details,
            **({"discovery_kind": spec["kind"]} if spec else {}),
            "expected_revision_id": head["current"]}


def pending(store, db, actor, body):
    room = _room(db, actor, body)
    if store.requires_intake(db, actor, "room:" + room):
        return {"room_id": room, "items": []}
    target = text(body["draft_id"], 32) if "draft_id" in body else None
    drafts = db.execute("SELECT * FROM handoff_drafts WHERE workspace=? AND room_id=? AND principal=? "
                        "AND state='pending' AND (? IS NULL OR id=?) ORDER BY rowid DESC LIMIT 10",
                        (*_owner(actor, room), target, target)).fetchall()
    sources = _sources(store, db, actor, room, drafts)
    items = []
    for draft in drafts:
        try:
            items.append(_preview(db, actor, room, draft, sources))
        except Problem as exc:
            if exc.status != 409:
                raise
            items.append({"draft_id": draft["id"], "blocked": exc.code})
    keys = [item["key"] for item in items if item.get("expected_revision_id")]
    if keys:
        view = store.state_view(db, actor, {"room_id": room, "keys": keys, "history": False})
        heads = {entry["key"]: entry["current"]["assertion"] for entry in view["states"] if entry["current"]}
        for item in items:
            if item.get("key") in heads:
                item["previous"] = heads[item["key"]]
    return {"room_id": room, "items": items}


def decide(store, db, actor, body, draft_id, action):
    room = _room(db, actor, body)
    edited = action == "confirm" and "lesson_record" in body
    if set(body) != ({"room_id", "lesson_record"} if edited else {"room_id"}):
        raise Problem(422, "invalid_draft_review")
    row = db.execute("SELECT * FROM handoff_drafts WHERE workspace=? AND room_id=? AND principal=? AND id=?",
                     (*_owner(actor, room), draft_id)).fetchone()
    if not row:
        raise Problem(404, "not_found")
    state = {"confirm": "confirmed", "dismiss": "dismissed"}[action]
    if row["state"] not in ("pending", state):
        raise Problem(409, "draft_already_decided")
    revision = row["revision_id"]
    if edited and row["state"] != "pending":
        raise Problem(409, "draft_already_decided")
    if row["state"] == "pending":
        if action == "confirm":
            scope = "room:" + room
            if store.requires_intake(db, actor, scope):
                raise Problem(409, "room_intake_required")
            sources = _sources(store, db, actor, room, [row])
            draft = _preview(db, actor, room, row, sources)
            if draft.get("review_only"):
                raise Problem(409, "unsettled_change")
            refs = json.loads(row["sources"])
            # Keep the literal original as evidence. The structured assertion
            # is a member-reviewed interpretation, never a fabricated quote.
            if draft.get("discovery_kind") == "lesson":
                from .auto_lessons import candidate, publish

                record = body.get("lesson_record", draft["record"])
                if candidate(record)[0] != draft["key"]:
                    raise Problem(422, "lesson_issue_changed")
                revision = publish(store, db, actor, room, draft["key"], record,
                                   draft["expected_revision_id"], "member-edited" if edited else "dsh-reviewed")
            else:
                if edited:
                    raise Problem(422, "invalid_draft_review")
                if refs:
                    evidence = sources[refs[0]]["evidence_id"]
                else:
                    evidence = store.evidence(db, actor, {"quote": row["private_text"], "source": "member-review",
                                                           "scope": scope, "evidence_mode": "quote"})["evidence_id"]
                proposed = store.publish(db, actor, {
                    "scope": scope, "kind": "decision", "key": draft["key"], "assertion": draft["record"],
                    "evidence_id": evidence, "expected_revision_id": draft["expected_revision_id"],
                    "depends_on": refs, "allow_declared": True,
                }, propose_shared=True)
                revision = proposed["revision_id"]
                store.manage_version(db, actor, revision, confirm=True)
        db.execute("UPDATE handoff_drafts SET state=?,revision_id=?,private_text=NULL WHERE id=?",
                   (state, revision, draft_id))
    return {"draft_id": draft_id, "state": state, "revision_id": revision}
