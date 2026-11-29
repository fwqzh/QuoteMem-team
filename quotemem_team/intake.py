"""Policy-grounded Room writing and owner-confirmed publication."""

import json
import re
import time
from uuid import uuid4

from . import positioning, rooms, workspace
from .room_quotes import quote_span
from .room_scope import RoomScope
from .store import Problem, Store, digest, encode, text
from .visibility import permits_derivation

PRIVATE_REQUEST = re.compile(r"这次(?:先)?留给我|仅限我自己|不要分享|do not share|keep (?:this|it) (?:private|to myself)", re.I)
CANDIDATE_FIELDS = {"quote", "category", "action", "audience", "support", "reason"}


def _operation(value):
    if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,128}", value):
        raise Problem(422, "idempotency_key_required")
    return value


def _lookup_batch(db, actor, room, operation, fingerprint):
    existing = db.execute("SELECT id,fingerprint FROM room_intakes "
                          "WHERE workspace=? AND room_id=? AND principal=? AND operation_id=?",
                          (actor["workspace"], room, actor["principal"], operation)).fetchone()
    if existing and existing["fingerprint"] != fingerprint:
        raise Problem(409, "idempotency_conflict")
    return existing["id"] if existing else None


def _source(db, actor, ref):
    evidence = Store.read_evidence(db, actor, ref)
    if "quote" not in evidence:
        raise Problem(422, "quotable_evidence_required")
    return {"id": ref, "quote": evidence["quote"], "scope": evidence["scope"],
            "source": evidence.get("source", ""), "provenance": evidence["provenance"]}


def _snapshot(db, actor, room, refs, task):
    room_position, member_position = positioning.current_profiles(db, actor, room)
    return {
        "room_version": room_position["version"], "member_version": member_position["version"],
        "room": room_position["profile"], "member": member_position["profile"],
        "evidence": [_source(db, actor, ref) for ref in refs],
        "task": workspace.get_task(db, actor, task) if task is not None else None,
        "feedback": [
            dict(row) for row in db.execute(
                "SELECT c.category,c.decision_kind,coalesce(length(CAST(v.assertion AS BLOB)) "
                "< json_extract(c.excerpt_span,'$.byte_end')-json_extract(c.excerpt_span,'$.byte_start'),0) AS narrowed "
                "FROM room_intakes b JOIN sharing_candidates c ON c.intake_id=b.id "
                "LEFT JOIN versions v ON v.id=c.revision_id "
                "WHERE b.workspace=? AND b.room_id=? AND b.principal=? "
                "AND c.decision_kind IN ('once','always','dismiss') "
                "ORDER BY b.created_at DESC,c.ordinal LIMIT 24",
                (actor["workspace"], room, actor["principal"]),
            )
        ],
    }


def _validate_candidate(candidate, sources):
    if not isinstance(candidate, dict) or set(candidate) != CANDIDATE_FIELDS:
        raise Problem(502, "invalid_sharing_proposal")
    quote = text(candidate["quote"], 4000)
    category = candidate["category"]
    if not isinstance(category, str) or not positioning.CATEGORY.fullmatch(category):
        raise Problem(502, "invalid_sharing_proposal")
    action, audience, support = candidate["action"], candidate["audience"], candidate["support"]
    if action not in ("share", "private", "review") or audience not in ("room", "maintainers"):
        raise Problem(502, "invalid_sharing_proposal")
    if support is not None and (not isinstance(support, str) or support not in sources):
        raise Problem(502, "invalid_sharing_proposal")
    return quote, category, action, audience, support, text(candidate["reason"], 500)


def _policy(snapshot, category, audience):
    if category in snapshot["member"]["private_categories"]:
        return "private"
    if category not in snapshot["room"]["categories"]:
        return "outside_room"
    grant = snapshot["member"]["grants"].get(category)
    if grant == "room" or grant == audience:
        return "granted"
    return "needs_grant"


def _room_support(binding, source):
    scope = source["scope"]
    return scope != "team" and permits_derivation(binding.storage_label, scope)


def _publish(db, actor, binding, candidate_id, body, source, span):
    """Commit the exact quoted excerpt and its revocable supporting source."""
    target = binding.storage_label
    if not _room_support(binding, source):
        raise Problem(422, "restricted_evidence")
    from .room_quotes import render

    excerpt = render(span, source["quote"])
    if excerpt != body:
        raise Problem(409, "draft_evidence_changed")
    copied = uuid4().hex
    db.execute(
        "INSERT INTO evidence(id,workspace,owner,scope,quote,source,evidence_mode,source_evidence_id) "
        "VALUES (?,?,?,?,?,?,'quote',?)",
        (copied, actor["workspace"], actor["principal"], target, body, source["source"], source["id"]),
    )
    db.execute("INSERT INTO room_evidence_spans VALUES (?,?,?)", (copied, source["id"], span.model_dump_json()))
    return Store.publish(db, actor, {"key": f"room-note-{candidate_id}", "assertion": body,
                                    "scope": target, "evidence_id": copied},
                         managed_intake=True)["revision_id"]


def _record_candidate(db, actor, room, batch, raw_id, record, snapshot, data, ordinal, private):
    sources = {source["id"]: source for source in snapshot["evidence"]}
    quote, category, action, audience, support_id, reason = _validate_candidate(data, sources)
    excerpt_span, excerpt = quote_span(raw_id, record, quote)
    source = sources.get(support_id)
    support_span = None
    if source is not None:
        try:
            support_span, rendered = quote_span(support_id, source["quote"], excerpt)
            if rendered != excerpt:
                support_span = None
        except Problem as error:
            if error.code != "ungrounded_candidate":
                raise
    binding = RoomScope(actor["workspace"], room, audience)
    policy = _policy(snapshot, category, audience)
    id_ = uuid4().hex
    if private or action == "private" or policy == "private":
        decision, state = "private", "private"
        revision = Store.publish(db, actor, {
            "key": f"room-note-{id_}", "assertion": excerpt, "scope": "private", "evidence_id": raw_id,
        }, managed_intake=True)["revision_id"]
    elif (action == "share" and policy == "granted" and support_span is not None
          and _room_support(binding, source)
          and (audience == "room" or rooms.require_member(db, actor, room) == "maintainer")):
        decision, state = "automatic", "shared"
        binding.authorize(db, actor)
        revision = _publish(db, actor, binding, id_, excerpt, source, support_span)
    else:
        decision, state, revision = None, "pending", None
    now = time.time() if decision else None
    room_version, member_version = snapshot["room_version"], snapshot["member_version"]
    db.execute(
        "INSERT INTO sharing_candidates VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (id_, batch, ordinal, category, action, audience, reason, excerpt_span.model_dump_json(), support_id,
         support_span.model_dump_json() if support_span else None, state, room_version, member_version,
         room_version if decision else None, member_version if decision else None,
         decision, actor["credential"] if decision else None, now, revision),
    )


def _drafts(db, actor, batch):
    from .room_quotes import QuoteSpanV1, render

    rows = db.execute(
        "SELECT c.*,b.evidence_id,b.credential,b.room_id FROM sharing_candidates c "
        "JOIN room_intakes b ON b.id=c.intake_id WHERE b.id=? AND b.workspace=? AND b.principal=? "
        "ORDER BY c.ordinal", (batch, actor["workspace"], actor["principal"]),
    )
    result = []
    for row in rows:
        result.append({name: row[name] for name in (
            "id", "category", "suggested_action", "audience", "rationale", "state",
            "room_version", "member_version", "decision_room_version", "decision_member_version",
            "decision_kind", "decision_actor", "revision_id", "credential",
        )})
        entry = result[-1]
        try:
            raw = _source(db, actor, row["evidence_id"])
            entry["text"] = render(QuoteSpanV1.model_validate_json(row["excerpt_span"]), raw["quote"])
        except Problem as failure:
            if failure.code != "not_found":
                raise
            entry.pop("rationale", None)
        if row["support_span"] is not None:
            try:
                src = _source(db, actor, row["support_id"])
                entry["support"] = {"id": src["id"], "scope": src["scope"],
                                    "quote": render(QuoteSpanV1.model_validate_json(row["support_span"]), src["quote"])}
            except Problem as failure:
                if failure.code != "not_found":
                    raise
        if row["decision_kind"] in ("once", "always") and "text" in entry and "support" in entry:
            entry["confirmed_text"] = entry["support"]["quote"]
    return {"intake_id": batch, "candidates": result}


def submit(store, workspace_id, authorization, room, body, operation, classify):
    room = rooms.room_id(room)
    operation = _operation(operation)
    record = text(body.get("record"), 4000)
    origin = text(body.get("source", "room-intake"), 1024)
    refs = body.get("evidence_ids", [])
    if not isinstance(refs, list) or len(refs) > 12:
        raise Problem(422, "invalid_intake_evidence")
    refs = list(dict.fromkeys(text(ref, 64) for ref in refs))
    task = text(body["task_id"], 64) if "task_id" in body else None
    context = text(body["task_context"], 2000) if "task_context" in body else ""
    private = body.get("private_only", False)
    if type(private) is not bool:
        raise Problem(422, "invalid_private_override")
    private = private or bool(PRIVATE_REQUEST.search(record)) or bool(PRIVATE_REQUEST.search(context))
    fingerprint = digest(body)
    with store.transaction() as db:
        actor = store.authenticate(db, workspace_id, authorization)
        rooms.require_member(db, actor, room)
        found = _lookup_batch(db, actor, room, operation, fingerprint)
        if found:
            return _drafts(db, actor, found)
        before = _snapshot(db, actor, room, refs, task)
    if classify is None:
        raise Problem(503, "sharing_model_not_configured")
    output = classify({**before, "record": record, "task_context": context, "private_only": private})
    if not isinstance(output, list) or not 1 <= len(output) <= 24:
        raise Problem(502, "invalid_sharing_proposal")
    with store.transaction(write=True) as db:
        actor = store.authenticate(db, workspace_id, authorization)
        rooms.require_member(db, actor, room)
        found = _lookup_batch(db, actor, room, operation, fingerprint)
        if found:
            return _drafts(db, actor, found)
        current = _snapshot(db, actor, room, refs, task)
        if current != before:
            raise Problem(409, "sharing_input_changed")
        batch = uuid4().hex
        raw_id = Store.evidence(db, actor, {"source": origin, "quote": record,
                                            "evidence_mode": "quote", "scope": "private"})["evidence_id"]
        db.execute(
            "INSERT INTO room_intakes VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (batch, actor["workspace"], room, actor["principal"], actor["credential"], operation, fingerprint,
             raw_id, task, current["task"]["generation"] if current["task"] else None, time.time()),
        )
        for ordinal, candidate in enumerate(output):
            _record_candidate(db, actor, room, batch, raw_id, record, current, candidate, ordinal, private)
        return _drafts(db, actor, batch)


def list_pending(db, actor, room):
    rooms.require_member(db, actor, rooms.room_id(room))
    batches = db.execute(
        "SELECT b.id AS intake_id,b.created_at,b.credential,count(c.id) AS pending "
        "FROM room_intakes b JOIN sharing_candidates c ON c.intake_id=b.id AND c.state='pending' "
        "WHERE b.workspace=? AND b.room_id=? AND b.principal=? GROUP BY b.id "
        "ORDER BY b.created_at DESC,b.id DESC LIMIT 20",
        (actor["workspace"], room, actor["principal"]),
    )
    return {"room_id": room, "items": list(map(dict, batches))}


def read(db, actor, room, batch):
    rooms.require_member(db, actor, rooms.room_id(room))
    if not db.execute(
        "SELECT 1 FROM room_intakes WHERE id=? AND workspace=? AND room_id=? AND principal=?",
        (batch, actor["workspace"], room, actor["principal"]),
    ).fetchone():
        raise Problem(404, "not_found")
    return _drafts(db, actor, batch)


def decide(db, actor, room, candidate, body):
    from .room_quotes import QuoteSpanV1, render

    room = rooms.room_id(room)
    rooms.require_member(db, actor, room)
    if actor["credential_kind"] != "human":
        raise Problem(403, "human_confirmation_required")
    choice = body.get("choice")
    if choice not in ("once", "always", "dismiss"):
        raise Problem(422, "invalid_sharing_decision")
    if choice == "dismiss" and {"excerpt", "support_id"} & body.keys():
        raise Problem(422, "invalid_sharing_decision")
    row = db.execute(
        "SELECT c.*,b.evidence_id,b.task_id,b.task_generation FROM sharing_candidates c "
        "JOIN room_intakes b ON b.id=c.intake_id WHERE c.id=? AND b.workspace=? AND b.room_id=? AND b.principal=?",
        (candidate, actor["workspace"], room, actor["principal"]),
    ).fetchone()
    if not row:
        raise Problem(404, "not_found")
    if row["state"] != "pending":
        if row["decision_kind"] == choice:
            if "excerpt" in body:
                confirmed = db.execute("SELECT assertion FROM versions WHERE id=?", (row["revision_id"],)).fetchone()
                if not confirmed or confirmed[0] != body["excerpt"]:
                    raise Problem(409, "sharing_already_decided")
            if "support_id" in body and row["support_id"] != body["support_id"]:
                raise Problem(409, "sharing_already_decided")
            return _drafts(db, actor, row["intake_id"])
        raise Problem(409, "sharing_already_decided")
    state, revision = "dismissed", None
    room_position, member_position = positioning.current_profiles(db, actor, room)
    members = member_position["profile"]
    category = row["category"]
    support_id, support_span = row["support_id"], row["support_span"]
    if choice != "dismiss":
        if category not in room_position["profile"]["categories"] or category in members["private_categories"]:
            raise Problem(409, "sharing_position_disallows_category")
        if row["task_id"] is not None:
            current_task = workspace.get_task(db, actor, row["task_id"])
            if current_task["generation"] != row["task_generation"]:
                raise Problem(409, "sharing_task_changed")
        binding = RoomScope(actor["workspace"], room, row["audience"])
        binding.authorize(db, actor)
        support_id = text(body.get("support_id", support_id), 64)
        supporting = _source(db, actor, support_id)
        original = _source(db, actor, row["evidence_id"])
        excerpt = render(QuoteSpanV1.model_validate_json(row["excerpt_span"]), original["quote"])
        if "excerpt" in body:
            edit = text(body["excerpt"], 4000)
            if edit not in excerpt:
                raise Problem(422, "ungrounded_candidate")
            excerpt = edit
        confirmed_span, _ = quote_span(supporting["id"], supporting["quote"], excerpt)
        revision = _publish(db, actor, binding, candidate, excerpt, supporting, confirmed_span)
        state, support_span = "shared", confirmed_span.model_dump_json()
        grants = members["grants"]
        if choice == "always" and grants.get(category) not in ("room", row["audience"]):
            member_position = positioning.edit(db, actor, room, {
                "expected_version": member_position["version"],
                "profile": {**members, "grants": {**grants, category: row["audience"]}},
                "reason": f"Human approved future {category} sharing",
                "evidence_ids": [supporting["id"]],
            }, member=True, direct=True)
    db.execute("UPDATE sharing_candidates SET state=?,decision_room_version=?,decision_member_version=?,"
               "decision_kind=?,decision_actor=?,decision_at=?,revision_id=?,support_id=?,support_span=? WHERE id=?",
               (state, room_position["version"], member_position["version"], choice, actor["credential"],
                time.time(), revision, support_id, support_span, candidate))
    return _drafts(db, actor, row["intake_id"])
