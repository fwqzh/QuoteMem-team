"""Opt-in GroupMemBench ablation over one domain's authorized transcript."""

from collections import Counter
from itertools import islice

from quotemem_team.search import terms
from quotemem_team.semantic import STOP_WORDS


def source_bank(topic, nearest, scope, transcript, question, count):
    """Reserve up to 20% for grounded hits outside the seeded topic pool."""
    words = terms(question) - STOP_WORDS
    anchors = set(sorted(words & transcript.term_weights.keys(),
                         key=lambda word: (-transcript.term_weights[word], word))[:5])
    outside = [node for node in nearest if node not in scope
               and anchors.intersection(transcript.by_node[node].words)]
    reserved = outside[:count // 5]
    pool = dict.fromkeys([*topic[:count - len(reserved)], *reserved, *topic, *nearest])
    return list(islice(pool, count))


def compact_prefix(prefix, visible):
    """Drop redundant single originals only. Preserve windows and unique phase cues."""
    parts = [visible.packets([passage]) for passage in prefix]
    occurrences = Counter((m["node"], m["body"]) for group in parts for m in group)
    kept = []
    phases = set()
    for index, (passage, group) in enumerate(zip(prefix, parts, strict=True)):
        if passage.startswith("[") and len(group) == 1:
            key = group[0]["node"], group[0]["body"]
            header = passage.split("\n", 1)[0]
            phase = passage.rpartition("\nConversation phase: ")[2] if "\nConversation phase: " in passage else ""
            cue = header.split(" / ", 1)[0], phase
            if index >= 3 and occurrences[key] > 1 and (not phase or cue in phases):
                occurrences[key] -= 1
                continue
            phases.add(cue)
        kept.append(passage)
    return kept
