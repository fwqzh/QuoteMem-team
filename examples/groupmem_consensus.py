"""Choose a preserved answer when independent memory routes support the same value."""

from dataclasses import dataclass
import re

from examples.groupmem_archive_answerability import explicitly_missing
from examples.groupmem_candidate_evidence import normalized_answer


WORD = re.compile(r"[\w]+(?:[.:'-][\w]+)*")
QUALIFIERS = frozenset({"no", "not", "never", "only", "except", "unless", "without", "before", "after"})


@dataclass(frozen=True)
class Candidate:
    name: str
    family: str
    text: str
    originals: frozenset = frozenset()


def agrees(left, right):
    """Accept matching short values or high-overlap answers with identical critical tokens."""
    a, b = (normalized_answer(value) for value in (left, right))
    if not a or not b:
        return False
    if a == b:
        return True
    if explicitly_missing(a) or explicitly_missing(b):
        return False
    words, other = (set(WORD.findall(value)) for value in (a, b))
    if min(len(words), len(other)) < 10:
        return False
    values = {word for word in words if word in QUALIFIERS or any(ch.isdigit() for ch in word)}
    other_values = {word for word in other if word in QUALIFIERS or any(ch.isdigit() for ch in word)}
    shared = len(words & other)
    return values == other_values and shared / len(words | other) >= 0.72 and shared / min(len(words), len(other)) >= 0.88


def separate(left, right):
    common = left & right
    return bool(left and right and left - right and right - left and 5 * len(common) <= 3 * len(left | right))


def choose(candidates, preferred, *, mode="source"):
    """Use the primary reader on ties and count each retrieval family once."""
    if mode not in {"exact", "family", "source"}:
        raise ValueError("Unknown consensus policy")
    choices = {item.name: item for item in candidates}
    baseline = choices[preferred]
    votes = {}
    for anchor in choices.values():
        if mode == "exact":
            votes[anchor.name] = sum(normalized_answer(option.text) == normalized_answer(anchor.text)
                                     for option in choices.values() if normalized_answer(option.text))
            continue
        supporting = {anchor.family}
        for option in choices.values():
            if option.family == anchor.family or not agrees(anchor.text, option.text):
                continue
            if mode == "family" or separate(anchor.originals, option.originals):
                supporting.add(option.family)
        votes[anchor.name] = len(supporting)
    threshold = 3 if mode == "exact" else 2
    most = max(votes.values())
    if most < threshold or votes[preferred] == most:
        return baseline, votes
    finalists = [item for name, item in choices.items() if votes[name] == most]
    if any(not agrees(left.text, right.text) for left in finalists for right in finalists):
        return baseline, votes
    return finalists[0], votes
