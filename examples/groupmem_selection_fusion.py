"""Pack shared and complementary originals from independent source selections."""

from collections import defaultdict

from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_evidence_inquiry import reader_context
from quotemem_team.search import terms


def reciprocal_ranks(rankings, available, *, rank_constant=60):
    scores = defaultdict(float)
    for ranking in rankings:
        for position, node in enumerate(dict.fromkeys(ranking), 1):
            if node in available:
                scores[node] += 1 / (rank_constant + position)
    return scores


def diverse_order(index, candidates, question):
    """Use raw message terms to trade rank agreement for complementary evidence."""
    if not candidates:
        return []
    vocabulary = terms(question) - SEARCH_NOISE
    query_weights = {term: index.term_weights.get(term, 0) for term in sorted(vocabulary)}
    query_total = sum(query_weights.values()) or 1.0
    peak = max(candidates.values())
    words = {node: index.by_node[node].words - SEARCH_NOISE for node in candidates}
    relevance = {}
    for node, rank_score in candidates.items():
        lexical = sum(query_weights[term] for term in sorted(words[node] & vocabulary)) / query_total
        relevance[node] = 0.75 * rank_score / peak + 0.25 * lexical
    selected = []
    remaining = set(candidates)
    redundancy = dict.fromkeys(remaining, 0.0)
    while remaining:
        best = min(remaining, key=lambda node: (-(0.65 * relevance[node] - 0.35 * redundancy[node]), node))
        remaining.remove(best)
        selected.append(best)
        for node in remaining:
            similarity = len(words[best] & words[node]) / max(1, len(words[best] | words[node]))
            redundancy[node] = max(redundancy[node], similarity)
    return selected


def fused_context(preview_index, baseline, selections, question, count, cap, *, diverse=False):
    """Render canonical messages under the reader's existing evidence size limit."""
    index = preview_index.transcript
    candidates = reciprocal_ranks(selections, index.by_node)
    if diverse:
        ordered = diverse_order(index, candidates, question)
    else:
        ordered = sorted(candidates, key=lambda node: (-candidates[node], node))
    passages = {}
    for node in ordered:
        message = index.by_node[node]
        phase = preview_index.episodes.episodes[preview_index.episodes.membership[node]].phase
        passages[node] = f"{message.render()}\nConversation phase: {phase}" if phase else message.render()
    packed = reader_context(baseline, list(passages.values()), count, cap)
    visible = set(packed)
    kept = [node for node, passage in passages.items() if passage in visible]
    return packed, kept
