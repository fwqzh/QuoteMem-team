"""Tokenization shared by selection and conservative invalidation."""


import re


def terms(value):
    return set(re.findall(r"\w+", value.casefold()))


def score(query_terms, key, assertion):
    return len(query_terms & terms(f"{key} {assertion}"))


def rank(query_terms, key, memory_id, assertion):
    relevance = score(query_terms, key, assertion)
    return (-relevance, key, memory_id) if relevance else None


def selected_cutoff(query, items, limit):
    memories = [item for item in items if "memory_id" in item and item.get("kind") != "required_memory"]
    if limit is None or len(memories) != limit:
        return None
    last = memories[-1]
    return rank(terms(query), last["key"], last["memory_id"], last["assertion"])
