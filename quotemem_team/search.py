"""Tokenization shared by selection and conservative invalidation."""


import re
from unicodedata import normalize


WORDS = re.compile(r"\w+")
# Capture runs so a product name next to Han text remains a separate token.
HAN_RUNS = re.compile(
    r"([\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    r"\U00020000-\U0002a6df\U0002a700-\U0002ee5f"
    r"\U0002f800-\U0002fa1f\U00030000-\U0003347f]+)"
)


def terms(value):
    value = normalize("NFKC", value).casefold()
    if value.isascii():
        return set(WORDS.findall(value))
    result = set()
    for word in WORDS.findall(value):
        for index, run in enumerate(HAN_RUNS.split(word)):
            if index % 2:
                result.update(run)
                result.update(run[i:i + 2] for i in range(len(run) - 1))
            elif run:
                result.add(run)
    return result


def score(query_terms, key, assertion):
    return len(query_terms & terms(f"{key} {assertion}"))


def searchable(assertion, kind, speaker=None, session_id=None):
    """A decision template's field names alone cannot connect two topics."""
    if kind == "decision" and (":" in assertion or "：" in assertion):
        from .handoff import fields
        record = fields(assertion)
        if record:
            assertion = " ".join(record.values())
    return " ".join(filter(None, (assertion, speaker, session_id)))


def rank(query_terms, key, memory_id, assertion, *, decision_fallback=False):
    return rank_score(score(query_terms, key, assertion), key, memory_id, decision_fallback=decision_fallback)


def rank_score(relevance, key, memory_id, *, decision_fallback=False):
    return (-relevance, key, memory_id) if relevance or decision_fallback else None


def selected_cutoff(query, items, limit, shared_only=False):
    memories = [item for item in items if "memory_id" in item and item.get("kind") != "required_memory"]
    if limit is None or len(memories) != limit:
        return None
    last = memories[-1]
    assertion = searchable(last["assertion"], last["memory_kind"], last.get("speaker"), last.get("session_id"))
    return rank(terms(query), last["key"], last["memory_id"], assertion,
                decision_fallback=shared_only and last["memory_kind"] == "decision")
