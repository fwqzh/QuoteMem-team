"""Find new originals using vocabulary shared by multiple authors."""

from collections import Counter, defaultdict
from itertools import zip_longest

from examples.groupmem_bridges import SEARCH_NOISE
from quotemem_team.search import terms


def candidate_banks(index, question, opened, visible, *, limit=100):
    """Contrast literal retrieval with expansion from independently voiced source terms."""
    focus = terms(question) - SEARCH_NOISE
    scores = index.scores(focus)
    direct = sorted(scores.keys() - visible, key=lambda node: (-scores[node], node))[:limit]

    support = defaultdict(dict)
    for node in dict.fromkeys(opened):
        item = index.by_node[node]
        shared = focus & item.words
        if not shared:
            continue
        weight = sum(index.term_weights[word] for word in sorted(shared))
        for word in item.words - focus - SEARCH_NOISE:
            if len(word) >= 4 and 3 <= len(index.postings[word]) <= max(8, len(index.by_node) // 20):
                support[word][item.author] = max(support[word].get(item.author, 0), weight)
    ranked = sorted((word for word, authors in support.items() if len(authors) >= 2),
                    key=lambda word: (-index.term_weights[word] * sum(support[word].values()), word))[:8]
    feedback = Counter()
    hits = Counter()
    for word in ranked:
        weight = index.term_weights[word]
        for node in index.postings[word]:
            feedback[node] += weight * index.length_weights[node]
            hits[node] += 1
    eligible = (node for node in feedback.keys() - visible if hits[node] >= 2 or scores.get(node))
    expanded = sorted(eligible, key=lambda node: (-(scores.get(node, 0) + 0.6 * feedback[node]), node))[:limit]
    mixed = dict.fromkeys(node for pair in zip_longest(expanded, direct) for node in pair if node is not None)
    return {"direct": direct, "expanded": expanded, "mixed": list(mixed)[:limit]}, ranked
