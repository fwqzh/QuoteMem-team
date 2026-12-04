"""Intent-aware, provenance-only record planning for answer synthesis.

The router never changes the retrieval arm. It selects a small set of records
to append after the window-neighbors context, applying source grounding,
explicit-supersession filtering, and stable ordering. Speculative replacement
language in a tentative record is never treated as a confirmed fact.
"""

import re

from examples import understand
from examples.memory_store import MemoryRecord

PLAN = {
    "temporal": (("event", "decision"), 1 / 3),
    "policy": (("decision",), 1 / 3),
    "experience": (("lesson", "decision"), 1 / 3),
    "persona": (("profile",), 1 / 3),
    "lookup": ((), 0.0),
}
DEFAULT_MIN_SUPPORT = 2
TERM = re.compile(r"[a-z0-9_]+")
EXPLICIT_RETRACTION = re.compile(
    r"\breplace(?:s|d)?\b|\binstead of\b|\bno longer\b|\bsupersede(?:s|d)?\b|"
    r"\brevoke(?:s|d)?\b|\bcancel(?:s|led)?\b|\brollback\b|\brevert\b", re.I)
STOP = set("the a an and or of for to in on by is are was were do does did with that "
           "this we our us i you he she they it should would could".split())


def _text(question):
    return understand.question_text(question)


def _terms(value):
    return {token for token in TERM.findall(str(value).lower())
            if len(token) > 3 and token not in STOP}


def _scope_matches(left, right):
    if left.source != right.source:
        return False
    if left.artifact and right.artifact:
        return left.artifact.casefold() == right.artifact.casefold()
    if left.scope and right.scope:
        return left.scope.casefold() == right.scope.casefold()
    return False


def superseded_ids(records):
    """IDs of earlier decisions explicitly retracted by a later same-scope one."""
    decisions = [record for record in records if record.kind == "decision"]
    by_id = {record.record_id: record for record in decisions}
    dropped = set()
    for record in decisions:
        earlier = by_id.get(record.supersedes)
        if (earlier and earlier.timestamp < record.timestamp
                and record.commitment == "committed"
                and EXPLICIT_RETRACTION.search(record.text)
                and _scope_matches(record, earlier)):
            dropped.add(earlier.record_id)
    decisions.sort(key=lambda record: record.sort_key)
    for index, later in enumerate(decisions):
        if later.commitment != "committed" or not EXPLICIT_RETRACTION.search(later.text):
            continue
        for earlier in decisions[:index]:
            if (earlier.record_id in dropped or earlier.timestamp >= later.timestamp
                    or not _scope_matches(earlier, later)):
                continue
            dropped.add(earlier.record_id)
    return dropped


def filter_active(records):
    """Remove only explicitly superseded records, preserving stable order."""
    records = list(records)
    dropped = superseded_ids(records)
    return [record for record in records if record.record_id not in dropped]


def _source_text(record, source_lookup):
    if source_lookup is None:
        return None
    if callable(source_lookup):
        return source_lookup(record)
    if isinstance(source_lookup, str):
        return source_lookup
    if isinstance(source_lookup, dict):
        key = (record.source, record.timestamp.isoformat(), record.speaker)
        return source_lookup.get(key, source_lookup.get(record.record_id))
    return None


def is_grounded(record, source_lookup):
    """A record is grounded when its quote is verbatim in the supplied source."""
    if not isinstance(record, MemoryRecord):
        return False
    source = _source_text(record, source_lookup)
    if isinstance(source, (list, tuple)):
        return any(record.text in str(item) for item in source)
    return bool(source) and record.text in str(source)


def grounded(records, source_lookup=None):
    return [record for record in records if is_grounded(record, source_lookup)]


def verification_gate(records, *, min_support=DEFAULT_MIN_SUPPORT):
    """Keep event/decision/lesson families with at least ``min_support`` records.

    Profiles are verbatim samples and are exempt. The gate is opt-in for the
    minimal layer; callers that need the historical ``>=2`` corroboration rule
    can pass ``min_support=2``.
    """
    if type(min_support) is not int or min_support < 1:
        raise ValueError("min_support must be a positive integer")
    groups = {}
    for record in records:
        if record.kind == "profile":
            continue
        key = (record.kind, (record.artifact or record.scope).casefold(), record.action)
        groups[key] = groups.get(key, 0) + 1
    return [record for record in records if record.kind == "profile"
            or groups[(record.kind, (record.artifact or record.scope).casefold(), record.action)]
            >= min_support]


def _score(record, question, entities, asker):
    text = f"{record.text} {record.artifact} {record.scope}".casefold()
    score = 0.0
    for entity in entities:
        if entity and entity.casefold() in text:
            score += 4.0
    if asker and asker.casefold() == (record.member or record.speaker).casefold():
        score += 3.0
    if record.kind == "decision":
        score += {"committed": 2.0, "proposal": 1.0, "tentative": 0.0}.get(
            record.commitment, 0.5)
    score += 0.25 * len(_terms(_text(question)) & _terms(text))
    return score


def select_records(store, question, *, intent=None, limit=12, source_lookup=None,
                   min_support=None):
    """Return append-only records for one intent, newest and strongest first."""
    if type(limit) is not int or limit < 0:
        raise ValueError("limit must be a nonnegative integer")
    intent = intent or understand.classify(_text(question))
    kinds, _fraction = PLAN.get(intent, ((), 0.0))
    if not kinds or limit == 0:
        return []
    candidates = []
    for kind in kinds:
        candidates.extend(store.of_kind(kind))
    if intent == "persona":
        name = understand.asker(_text(question)).casefold()
        candidates = [record for record in candidates
                      if name and record.speaker.casefold() == name]
    candidates = filter_active(grounded(candidates, source_lookup))
    if min_support is not None:
        candidates = verification_gate(candidates, min_support=min_support)
    entities = understand.entities(_text(question))
    asker = understand.asker(_text(question))
    candidates = sorted(
        candidates,
        key=lambda record: (-_score(record, question, entities, asker),
                            -record.timestamp.timestamp(), record.sort_key),
    )
    selected, seen, families = [], set(), {kind: 0 for kind in kinds}
    # Keep a compact, stable representation; do not let one family monopolise.
    per_kind = max(1, limit // max(1, len(kinds)))
    for record in candidates:
        if record.record_id in seen or families[record.kind] >= per_kind:
            continue
        seen.add(record.record_id)
        families[record.kind] += 1
        selected.append(record)
        if len(selected) >= limit:
            break
    return selected


route = select_records


__all__ = ["PLAN", "DEFAULT_MIN_SUPPORT", "superseded_ids", "filter_active",
           "is_grounded", "grounded", "verification_gate", "select_records", "route"]
