"""QuoteMem-style Add and Search for a selected Team workspace."""

import json

from quotemem.adapters.http.models import AddResponseV1, SearchRequestV1, parse_add_body
from quotemem.core.add_outcome import AddOutcomeV1
from quotemem.core.errors import QuoteMemError

from . import decision_drafts, room_history, rooms, semantic
from .store import Problem, digest, encode, text


def execute(store, workspace, authorization, route, raw, embed=None):
    # Authenticate before interpreting user_id as a Room, including replayed writes.
    with store.transaction() as db:
        store.authenticate(db, workspace, authorization)
    try:
        if route == "add":
            request = parse_add_body(raw)
        elif route == "search":
            request = SearchRequestV1.from_body(raw, max_top_k=100, default_top_k=10)
        else:
            raise Problem(404, "not_found")
    except QuoteMemError:
        raise Problem(422, "invalid_compat_request") from None

    room = rooms.room_id(request.user_id)
    if route == "add":
        with store.transaction(write=True) as db:
            actor = store.authenticate(db, workspace, authorization)
            rooms.require_member(db, actor, room)
            return add(store, db, actor, room, request)

    if request.as_of is not None or request.options or request.time_order is not None:
        raise Problem(422, "unsupported_search_options")
    body = {"room_id": room, "query": text(request.query, 2000), "shared_only": True,
            "max_items": request.top_k, "budget_bytes": 65536}
    with store.transaction() as db:
        rooms.require_member(db, store.authenticate(db, workspace, authorization), room)
    vector = semantic.query_vector(store, workspace, authorization, body, embed) if embed else None
    with store.transaction(write=True) as db:
        actor = store.authenticate(db, workspace, authorization)
        result = store.build(db, actor, body, semantic_query=vector)
    return {"data": [{"id": item["revision_id"], "content": "\n".join(filter(None, (item.get("source"), item["assertion"])))}
                     for item in result["items"]]}


def add(store, db, actor, room, request):
    if any(message.source_participant is not None or message.entity_bindings for message in request.messages):
        raise Problem(422, "unsupported_message_metadata")
    session = request.session_id
    identity = [room, session, request.request_id]
    operation = (actor["workspace"], actor["principal"], "compat/add", digest(identity))
    fingerprint = digest(request.model_dump(mode="json"))
    old = db.execute("SELECT fingerprint,result FROM operations WHERE workspace=? AND owner=? AND route=? AND id=?",
                     operation).fetchone()
    if old is not None:
        if old["fingerprint"] != fingerprint:
            raise Problem(409, "idempotency_conflict")
        return json.loads(old["result"])
    scope = "room:" + room
    if store.requires_intake(db, actor, scope):
        raise Problem(409, "room_intake_required")
    turns = []
    for ordinal, message in enumerate(request.messages):
        content = text(message.content, 4000)
        source = encode({"session": session, "ordinal": ordinal, "role": message.role,
                         "speaker": message.speaker, "timestamp": message.timestamp})
        evidence = store.evidence(db, actor, {"scope": scope, "source": source, "quote": content,
                                              "evidence_mode": "quote"})
        version = store.publish(db, actor, {
            "key": "compat-" + digest([actor["principal"], *identity, ordinal]),
            "scope": scope, "assertion": content, "evidence_id": evidence["evidence_id"], "allow_declared": True,
        }, propose_shared=True)
        room_history.register_message(db, version["revision_id"], message.speaker, session)
        store.manage_version(db, actor, version["revision_id"], confirm=True)
        turns.append((version["revision_id"] if message.role == "user" else None, content))
    decision_drafts.discover_import(db, actor, room, turns)
    response = AddResponseV1.from_request(request, AddOutcomeV1(added=len(request.messages))).model_dump(mode="json")
    db.execute("INSERT INTO operations VALUES (?,?,?,?,?,?)", (*operation, fingerprint, encode(response)))
    return response
