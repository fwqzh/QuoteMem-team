"""Evidence-backed handoffs projected from Room decision revisions."""

import json
import re

from . import rooms


LABELS = {
    "decision": "decision", "决定": "decision", "决策": "decision",
    "reason": "reason", "原因": "reason",
    "owner": "owner", "负责人": "owner",
    "backup": "backup", "备份负责人": "backup", "备份": "backup",
    "reviewer": "reviewer", "审核人": "reviewer", "复核人": "reviewer",
    "announcer": "announcer", "通知人": "announcer", "公布人": "announcer",
}
ROLES = ("owner", "backup", "reviewer", "announcer")
OPEN = re.compile(r"[?？]|\b(?:tbd|tba|unknown|pending|unassigned|none|unconfirmed|to be|not yet|"
                  r"please|should|could|confirm|announce|post|name the)\b|待定|未定|待确认|待指定|未知|"
                  r"未指定|未确认|待公布|暂无|未分配|请|负责公布|通知负责人|^无$|^[-—]+$", re.I)


def fields(record):
    """Only read explicit, single-valued labels in a complete decision record."""
    parsed = {}
    for line in record.splitlines():
        if not line.strip():
            continue
        pair = re.split("[:：]", line, maxsplit=1)
        name = LABELS.get(pair[0].strip().casefold())
        if not name or name in parsed or len(pair) != 2 or not pair[1].strip():
            return None
        value = pair[1].strip()
        if name in ROLES and (len(value) > 120 or OPEN.search(value)):
            return None
        parsed[name] = value
    return parsed if "decision" in parsed else None


def assignment(kind, assertion, quote, *, reviewed=False):
    # Reviewed drafts record an extractive assertion alongside the actual
    # original wording. The flag comes from the server-side review ledger.
    if kind != "decision" or (assertion != quote and not reviewed):
        return None
    parsed = fields(assertion)
    if parsed is None:
        return None
    return {**{role: parsed.get(role) for role in ROLES},
            "status": "assigned" if "owner" in parsed else "unresolved"}


def propose(store, db, actor, body):
    """Propose an exact quote. Use the regular confirmation and replacement protocol."""
    from .store import Problem, text

    room = rooms.room_id(body.get("room_id"))
    rooms.require_member(db, actor, room)
    scope = f"room:{room}"
    if store.requires_intake(db, actor, scope):
        raise Problem(409, "room_intake_required")
    evidence_id = body.get("evidence_id")
    if evidence_id is not None:
        if "source" in body or "record" in body:
            raise Problem(422, "ambiguous_handoff_source")
        evidence_id = text(evidence_id, 64)
        record = store.read_evidence(db, actor, evidence_id).get("quote")
    else:
        record = text(body.get("record"), 4000)
        evidence_id = store.evidence(db, actor, {"quote": record, "source": body.get("source"),
                                                 "scope": scope, "evidence_mode": "quote"})["evidence_id"]
    if not record or fields(record) is None:
        raise Problem(422, "invalid_handoff_record")
    options = {name: body[name] for name in ("key", "expected_revision_id", "depends_on") if name in body}
    return store.publish(db, actor, {**options, "assertion": record, "kind": "decision", "scope": scope,
                                    "allow_declared": body.get("allow_declared") is True,
                                    "evidence_id": evidence_id}, propose_shared=True)


def _summary(item):
    evidence = item["evidence"]
    explicit = item.get("responsibility")
    data = fields(item["assertion"]) if explicit else {}
    return {"decision": data.get("decision", item["assertion"]), "reason": data.get("reason"),
            "responsibility": explicit or {"status": "unresolved", **dict.fromkeys(ROLES)},
            "revision_id": item["revision_id"], "recorded_by": item["author"],
            "valid_from_seq": item["valid_from_seq"], "valid_to_seq": item["valid_to_seq"],
            "evidence": evidence}


def read(store, db, actor, body):
    """Read a confirmed decision and its supporting statements within one Room."""
    from .room_history import states
    from .store import Problem, text

    limit = body.get("history_limit", 3)
    if type(limit) is not int or not 0 <= limit <= 10:
        raise Problem(422, "invalid_history_limit")
    room = rooms.room_id(body.get("room_id"))
    at = body.get("at_seq")
    if "key" not in body:
        view = states(db, actor, {"room_id": room, "at_seq": at, "limit": 10, "history": False},
                      recent_decisions=True)
        recent = []
        for entry in view["states"]:
            item = _summary(entry["current"])
            recent.append({"key": entry["key"], "decision": item["decision"][:160],
                           "valid_from_seq": item["valid_from_seq"]})
        recent.sort(key=lambda row: row["valid_from_seq"] or 0, reverse=True)
        return {"room_id": room, "at_seq": at, "recent": recent}
    key = text(body["key"], 120)
    view = store.state_view(db, actor, {"room_id": room, "key": key, "at_seq": at})
    entry = next(iter(view["states"]), {})
    current = entry.get("current")
    result = {"room_id": room, "key": key, "at_seq": at, "current": None, "history": [],
              "support": [], "support_truncated": False}
    if not current or current["kind"] != "decision":
        return result
    result["current"] = _summary(current)
    past = [row for row in entry["history"] if row["kind"] == "decision" and not row["current"]
            and row["valid_to_seq"] is not None]
    result["history"] = [_summary(row) for row in past[:limit]]
    refs = current["dependencies"]
    if refs:
        # Read the requested revisions only. A dependency can never expand the audience.
        result["support_truncated"] = len(refs) > 10
        sources = states(db, actor, {"room_id": room, "at_seq": at, "history": False},
                         revisions=refs[:10])
        for source in sources["states"]:
            row = source["current"]
            if not row or row["revision_id"] not in refs:
                continue
            result["support"].append({"key": source["key"], "revision_id": row["revision_id"],
                                      "speaker": row.get("speaker"), "session_id": row.get("session_id"),
                                      "recorded_by": row["author"], "statement": row["assertion"],
                                      "evidence_id": row["evidence"]["id"]})
        reviewed = db.execute("SELECT sources FROM handoff_drafts WHERE revision_id=? AND state='confirmed'",
                              (current["revision_id"],)).fetchone()
        if reviewed:
            positions = {ref: i for i, ref in enumerate(json.loads(reviewed[0]))}
            result["support"].sort(key=lambda row: positions.get(row["revision_id"], len(positions)))
            meta = db.execute("SELECT hs.spec FROM handoff_semantics hs JOIN handoff_drafts hd "
                              "ON hd.id=hs.draft_id WHERE hd.revision_id=?", (current["revision_id"],)).fetchone()
            if meta and len(result["support"]) >= 2 and len(result["support"]) == len(positions):
                spec = json.loads(meta[0])
                new, old, *objections = result["support"]
                if spec["kind"] == "transition" and spec["status"] == "adopted":
                    result["current"]["transition"] = {
                        "previous_speaker": old["speaker"], "speaker": new["speaker"],
                        "before": old["statement"][slice(*spec["before"])],
                        "after": new["statement"][slice(*spec["decision"])],
                        "objections": [{"speaker": s["speaker"], "statement": s["statement"],
                                        "revision_id": s["revision_id"]} for s in objections],
                    }
    return result
