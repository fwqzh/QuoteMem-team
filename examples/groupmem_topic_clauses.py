"""Rank original decision clauses within the full topic of an opened source."""

from collections import Counter
from math import log1p

from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_source_spans import spans
from examples.groupmem_updates import COMMIT, REVISION, TENTATIVE, update_query
from quotemem_team.search import terms


class TopicClauses:
    """Score concentrated question evidence using term rarity within each topic."""

    def __init__(self, topics):
        self.topics = topics
        self.scope_df = {}
        for scope, (_, nodes) in topics.series.items():
            frequencies = Counter(word for node in nodes for word in topics.transcript.by_node[node].words)
            self.scope_df[scope] = {
                word: log1p((len(nodes) - frequency + 0.5) / (frequency + 0.5))
                for word, frequency in frequencies.items()
            }
        self.clauses = {}

    def _clauses(self, node):
        if node not in self.clauses:
            original = self.topics.transcript.by_node[node]
            self.clauses[node] = tuple(
                (part, terms(part.quote),
                 bool(COMMIT.search(part.quote) or REVISION.search(part.quote)) and not TENTATIVE.search(part.quote))
                for part in spans(original)
            )
        return self.clauses[node]

    def rank(self, question, candidates, *, limit=36):
        """Return the best original excerpt per source within the supplied IDs."""
        focus = terms(question) - SEARCH_NOISE
        if not focus or limit <= 0:
            return []
        current = update_query(question)
        scored = []
        totals = {}
        for node in sorted(candidates):
            item = self.topics.transcript.by_node[node]
            if not item.words & focus:
                continue
            scope = self.topics.membership[node]
            idf = self.scope_df[scope]
            if scope not in totals:
                totals[scope] = sum(idf[word] for word in sorted(focus & idf.keys()))
            total = totals[scope]
            if total == 0:
                continue
            best = None
            for part, vocabulary, state_cue in self._clauses(node):
                matches = focus & vocabulary & idf.keys()
                if not matches:
                    continue
                mass = sum(idf[word] for word in sorted(matches)) / total
                concentration = min(1.0, len(matches) / max(1, len(vocabulary)) * 4)
                score = mass + 0.22 * mass * concentration
                if current and state_cue and len(matches) >= min(2, len(focus)):
                    score += 0.13 * mass
                if best is None or score > best[0]:
                    best = score, part
            if best is not None:
                score, part = best
                scored.append((-score, node, part))
        scored.sort()
        return [part for _, _, part in scored[:limit]]
