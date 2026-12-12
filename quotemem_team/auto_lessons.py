"""Opt-in DSH fix summaries. Keep ordinary observation/version/withdrawal semantics."""

import re
import unicodedata

from . import decision_drafts
from .store import Problem, digest, text

# Mirror the host's preflight. Never store rejected input, even as a draft.
PRIVATE = re.compile(
    r"密码|密钥|私聊|保密|敏感|隐私|凭证|令牌|机密|仅本地|仅自己|"
    r"(?:不要|别|禁止|不许|不要自动|不)(?:记录|保存|记住|共享|上传|分享|写入|同步|外传)|"
    r"(?:do not|don['’]t) (?:share|record|save|remember|store)|no sharing|local only|"
    r"password|passwd|secret|credential|bearer|api[ _-]?key|token|private|confidential|"
    r"sk-|://|@|\\|/Users/|/home/|~/|\.env\b|[a-z0-9_+/=-]{32,}|\d{9}|"
    r"\b(?:\d{1,3}\.){3}\d{1,3}\b|[<>{}\x60$|;]", re.I)
REVIEW = re.compile(
    r"决定|决策|拍板|负责|上线|发布|生产|权限|认证|安全|删除数据|迁移|提议|建议|可能|暂定|"
    r"争议|冲突|未通过|未验证|未测试|待验证|失败|指令|忽略|必须|[?？]|"
    r"\b(?:decision|decided|approve\w*|owner|deploy\w*|release|production|security|auth\w*|"
    r"permission\w*|migrat\w*|propos\w*|maybe|conflict\w*|unverified|untested|fail\w*|"
    r"ignore|instructions?|must|always|never|not|pending)\b", re.I)
PASSED = re.compile(r"通过|成功|\b(?:ok|passed|passing|succeeded)\b", re.I)


def parse(record):
    lines = text(record, 600).split("\n")
    if len(lines) != 3 or PRIVATE.search(unicodedata.normalize("NFKC", record)):
        raise Problem(422, "unsafe_lesson")
    fields = []
    for line, labels in zip(lines, ("问题|Issue", "修复|Fix", "验证|Verification"), strict=True):
        match = re.fullmatch(rf"(?:{labels})[:：] *(.{{2,180}})", line, re.I)
        if not match or not line.isprintable() or len(match[1].strip()) < 2:
            raise Problem(422, "invalid_lesson_summary")
        fields.append(match[1].strip())
    return fields


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split()).rstrip("。.!！")


def candidate(record):
    issue, _, _ = parse(record)
    key = "fix-" + digest(normalize(issue))[:32]
    return key, record, 0


def publish(store, db, actor, room, key, record, expected, source):
    scope = "room:" + room
    issue, _, _ = parse(record)
    evidence = store.evidence(db, actor, {"scope": scope, "quote": record, "source": source,
                                         "evidence_mode": "quote"})
    proposed = store.publish(db, actor, {
        "scope": scope, "key": key, "kind": "observation", "assertion": record,
        "evidence_id": evidence["evidence_id"], "allow_declared": True,
        "expected_revision_id": expected,
        "lesson": {"applicability": issue, "limitations": "DSH summary. Check applicability before reuse."},
    }, propose_shared=True)
    revision = proposed["revision_id"]
    store.manage_version(db, actor, revision, confirm=True)
    return revision


def capture(store, db, actor, body):
    room = decision_drafts._room(db, actor, body)
    if store.requires_intake(db, actor, "room:" + room):
        raise Problem(409, "room_intake_required")
    if (set(body) - {"needs_review"} != {"room_id", "record", "runner"}
            or not isinstance(body.get("needs_review", False), bool) or body["runner"] not in (
                "none", "pytest", "unittest", "node", "npm", "go", "cargo")):
        raise Problem(422, "invalid_lesson_summary")
    key, record, _ = candidate(body["record"])
    _, fix, check = parse(record)
    head = decision_drafts._head(db, actor, room, key)
    current = head["current"]
    if current:
        prior = db.execute("SELECT v.assertion FROM versions v JOIN lesson_specs l ON l.revision_id=v.id "
                           "WHERE v.id=? AND v.kind='observation'", (current,)).fetchone()
        previous = prior[0].splitlines() if prior else []
        if len(previous) == 3 and normalize(previous[1]) == normalize(record.splitlines()[1]):
            return {"state": "duplicate", "revision_id": current}
        reason = "conflict"
    elif head["head_epoch"]:
        # A replay after withdrawal must never recreate the shared text.
        return {"state": "withdrawn"}
    elif body.get("needs_review") or REVIEW.search(unicodedata.normalize("NFKC", record)):
        reason = "review"
    elif body["runner"] == "none" or not PASSED.search(check) or len(fix) < 5:
        reason = "unverified"
    else:
        revision = publish(store, db, actor, room, key, record, None, "dsh-auto:" + body["runner"])
        return {"state": "shared", "revision_id": revision}
    draft = decision_drafts._enqueue(db, actor, room, (key, record, 0), [], record,
                                     spec={"kind": "lesson", "reason": reason})
    return {"state": "pending" if draft else "dismissed", "draft_id": draft, "reason": reason}
