"""Expose corpus vocabulary and scope coverage before an archive follow-up."""

from collections import Counter, defaultdict
from dataclasses import dataclass

from examples.groupmem_bridges import SEARCH_NOISE
from quotemem_team.search import terms


@dataclass(frozen=True)
class SearchScope:
    phase: str
    channel: str
    hits: int
    strongest: float
    coverage: tuple[str, ...]
    vocabulary: tuple[str, ...]

    def render(self):
        return (
            f"phase={self.phase or '(unlabeled)'} | channel={self.channel} | lexical hits={self.hits}"
            f" | matching cues={', '.join(self.coverage) or '(none)'}"
            f" | other archive terms={', '.join(self.vocabulary) or '(none)'}"
        )


def survey(catalog, query, *, rows=6):
    """Summarize lexical matches in the already authorization-scoped catalog."""
    index = catalog.index
    words = terms(query) - SEARCH_NOISE
    scores = index.scores(words)
    if not scores or rows <= 0:
        return ()

    lanes = defaultdict(list)
    for node in sorted(scores, key=lambda node: (-scores[node], node)):
        message = index.by_node[node]
        phase = catalog.phase_names.get(catalog.phase_by_node.get(node), "")
        lanes[phase, message.channel].append(node)

    results = []
    for (phase, channel), nodes in lanes.items():
        samples = [index.by_node[node].words for node in nodes[:20]]
        vocabulary = Counter(word for sample in samples for word in sample if word not in words and word not in SEARCH_NOISE)
        aliases = sorted(
            (word for word, count in vocabulary.items() if count >= 2 and len(word) >= 3 and not word.isdecimal()),
            key=lambda word: (-vocabulary[word] * index.term_weights[word], word),
        )
        cues = set().union(*samples) & words
        coverage = sorted(cues, key=lambda cue: (-index.term_weights[cue], cue))
        results.append(SearchScope(phase, channel, len(nodes), scores[nodes[0]], tuple(coverage[:6]), tuple(aliases[:6])))
    return tuple(sorted(results, key=lambda scope: (-scope.strongest, scope.phase, scope.channel))[:rows])
