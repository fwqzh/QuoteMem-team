"""Conservative, extractive decision cues for short team messages. No model call."""

import re

from .handoff import LABELS, ROLES, fields


# Brackets give a stable topic across reschedules. The channel alone never
# establishes that two conversations belong to the same decision.
LEAD = re.compile(
    r"^(?:\[(?P<key>[\w .-]{1,80})\]|【(?P<topic>[\w .-]{1,80})】)?\s*"
    r"(?:(?:(?:我们|团队|大家)?(?:最终|已经|一致|正式)?决定(?:了)?|最终决策|最终确定|拍板了?|那就定了|定了)"
    r"\s*[：:,，]?\s*|(?:(?:final\s+)?decision|approved|confirmed|locked(?:\s+in)?|final call)\s*:\s*"
    r"|(?:we|the team)\s+(?:have\s+)?(?:decided|agreed)\s+(?:to\s+|that\s+)?)"
    r"(?P<body>.+)", re.I | re.S)
UNSETTLED = re.compile(
    r"[?？]|建议|提议|考虑|假设|可能|如果|要不|能否|是否|撤销|作废|尚未|待定|暂定|待确认|未决定|先别|不确定|还没|再议|讨论一下|请大家|[吗么吧]$"
    r"|\b(?:if|unless|maybe|might|perhaps|tentative|proposed?|suggest|pending|unconfirmed|"
    r"tbd|tba|undecided|cancelled|canceled|retracted|should|could|conditionally|assuming|assumes|"
    r"or|versus|vs|i['’](?:d|ll|m)|i (?:will|would|think|can)|on my side|once|we need|"
    r"who|what|which|whether)\b|[—–-]\s*no,|谁来|何时|还要确认|待审批|还是|二选一|没定", re.I)
DETAIL = re.compile(
    r"^(?P<label>原因|负责人|复核人|审核人|备份负责人|备份|通知人|公布人|reason|owner|reviewer|backup|announcer)"
    r"\s*(?:[：:]|是|为|is\b)\s*(?P<value>.+)$", re.I)
PERSON = re.compile(r"(?:改由|由)?(?P<name>@?[\w.-]{1,30}?)(?:来)?(?P<action>负责|复核|审核|备份|公布|通知)")
ACTION = {"负责": "owner", "复核": "reviewer", "审核": "reviewer", "备份": "backup",
          "公布": "announcer", "通知": "announcer"}
UNNAMED = re.compile(r"^(?:我|你|他|她|我们|大家|有人|他人|谁|待通知|待安排|未知|另行指定|未明确|"
                     r"me|we|you|they|someone|unknown|n/?a)$", re.I)
AMBIGUOUS = re.compile(r"负责|通知|公布|安排|指定|待选|待补|待分配|待决|还未|或|/|、|以及|不|没|未|"
                       r"无需|拒绝|暂|不能|再找|建议|希望|^让|^请|^由|^改为|\b(?:or|not|no|either|and)\b", re.I)
LABEL = {"decision": "决定", "reason": "原因", "owner": "负责人", "reviewer": "复核人",
         "backup": "备份", "announcer": "公布人"}
SPLIT = re.compile(r"[\n。；，]|(?<=\S)\.(?=\s|$)|[,;](?=\s*(?:owner|reason|reviewer|backup|announcer)\s*:)", re.I)
REASON = re.compile(r"(?:因为|原因是|由于|\s+because\s+)", re.I)


def _detail(part):
    if match := DETAIL.fullmatch(part):
        return LABELS[match["label"].casefold()], match["value"].strip()
    if match := PERSON.fullmatch(part):
        return ACTION[match["action"]], match["name"]
    if match := re.fullmatch(r"(?:因为|由于|because\s+)(.+)", part, re.I):
        return "reason", match[1].strip()


def _parts(body):
    return [x.strip() for x in SPLIT.split(body.strip()) if x.strip()]


def _unsafe(body):
    return (len(body) > 1000 or UNSETTLED.search(body.rstrip("。.!！ ")) or
            re.search(r"[\x00-\x08\x0b-\x1f]|\x60{3}|https?://|密码|密钥|私聊|不要分享|"
                      r"\b(?:sk-[\w-]{6,}|bearer\s+|password|api[_-]?key|secret|token)\b", body, re.I))


def extract(message, following=()):
    """Return a draft made of source substrings and a count of adjacent replies used."""
    if len(message) > 1000 or not (match := LEAD.fullmatch(message.strip())) or _unsafe(message):
        return None
    parts = _parts(match["body"])
    if not parts or len(parts[0]) < 2 or _detail(parts[0]):
        return None
    first = REASON.split(parts[0], maxsplit=1)
    values = {"decision": first[0].strip()}
    if len(first) > 1:
        values["reason"] = first[1].strip()
    if len(values["decision"]) < 2 or values["decision"] in ("如下", "如下：", "再说"):
        return None
    # Only a single explicit assignment. Two entities owning different
    # subtasks must never become one owner of the entire decision.
    owner = re.fullmatch(r"(@[\w.-]+|[A-Z][\w.-]*) owns ([\w /-]+)", values["decision"])
    if owner and not re.search(r"\b(?:and|owns)\b", owner[2], re.I):
        if owner[1].casefold() not in {"it", "he", "she", "someone", "nobody", "everyone", "anyone", "whoever"}:
            values["owner"] = owner[1]

    def merge(details):
        for name, value in details:
            if name in values or (name in ROLES and (UNNAMED.fullmatch(value) or AMBIGUOUS.search(value))):
                return False
            values[name] = value
        return True

    details = [_detail(part) for part in parts[1:]]
    if not all(details) or not merge(details):
        return None
    used = 0
    for extra in following:
        if _unsafe(extra):
            break
        details = [_detail(part) for part in _parts(extra)]
        if not details or not all(details):
            break
        if not merge(details):
            return None
        used += 1
    key = (match["key"] or match["topic"] or values["decision"]).strip()
    record = "\n".join(f"{label}：{values[name]}" for name, label in LABEL.items() if name in values)
    if not 1 <= len(key) <= 120 or len(record) > 4000 or fields(record) != values:
        return None
    return key, record, used


# Imported team posts often mix a status report, an explicit decision line
# and questions. Match a complete line, never strip a conditional clause or
# pick between two competing decisions. Private host messages stay whole.
MARKER = re.compile(r"(?im)^[ \t]*(?:[-*] )?(?:\[[^\]\n]{1,80}\]|【[^】\n]{1,80}】)?[ \t]*"
                    r"(?:(?:(?:final )?decision|approved|confirmed|locked(?: in)?|final call)\s*:"
                    r"|(?:我们|团队|大家)?(?:最终|已经|一致|正式)?决定|最终决策|最终确定|拍板|那就定了|定了)")
REVISED = re.compile(r"撤销|作废|更正|取消上述|先别|暂缓执行|不再负责|\b(?:correction|retracted|"
                     r"superseded|disregard|scratch that|on hold|not final|no longer)\b", re.I)


def extract_import(message, following=()):
    if REVISED.search(message):
        return None
    candidate = extract(message, following)
    if candidate or "\n" not in message or not MARKER.search(message):
        return candidate
    lines = [line.strip().removeprefix("- ").removeprefix("* ") for line in message.splitlines() if line.strip()]
    starts = [i for i, line in enumerate(lines) if MARKER.match(line)]
    if len(starts) != 1:
        return None
    index = starts[0]
    # Preserve role and reason lines attached to this decision. A later
    # unrelated section ends the excerpt and cannot supply an assignment.
    end = index + 1
    while end < len(lines) and _detail(lines[end]):
        end += 1
    return extract("\n".join(lines[index:end]), following if end == len(lines) else ())
