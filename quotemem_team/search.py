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


def rank(query_terms, key, memory_id, assertion, *, decision_fallback=False):
    return rank_score(score(query_terms, key, assertion), key, memory_id, decision_fallback=decision_fallback)


def rank_score(relevance, key, memory_id, *, decision_fallback=False):
    return (-relevance, key, memory_id) if relevance or decision_fallback else None


def rank_state(query, key, current, history):
    """Use earlier wording to find a lineage without returning it as the current state."""
    key_hits = query & terms(key)
    current_hits = key_hits | (query & terms(current["assertion"]))
    strongest = len(current_hits)
    match = {"kind": "selected_revision" if current_hits - key_hits else "key",
             "revision_id": current["revision_id"]}
    for version in history:
        hits = key_hits | (query & terms(version["assertion"]))
        if len(hits) > strongest:
            strongest = len(hits)
            match = {"kind": "earlier_revision", "revision_id": version["revision_id"]}
    if not strongest:
        return None
    return (-strongest, -len(current_hits), key), match


def selected_cutoff(query, items, limit, shared_only=False):
    memories = [item for item in items if "memory_id" in item and item.get("kind") != "required_memory"]
    if limit is None or len(memories) != limit:
        return None
    last = memories[-1]
    return rank(terms(query), last["key"], last["memory_id"], last["assertion"],
                decision_fallback=shared_only and last["memory_kind"] == "decision")
