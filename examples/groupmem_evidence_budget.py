"""Pack exact original clauses under a reader budget while covering missing facets."""

from collections import Counter
from dataclasses import dataclass
import re

from examples.groupmem_evidence_paths import FIRST_PERSON
from examples.groupmem_relation_index import requested, source_relations
from examples.groupmem_source_spans import LITERAL, MAX_ATOM, STARTS_WITH_REFERENCE, SourceSpan, facets, spans
from quotemem_team.search import terms


MAX_SOURCES = 14
FOR = re.compile(r"\b(?:for|about|using|during|regarding|in relation to|as part of)\b", re.I)


@dataclass(frozen=True)
class Option:
    excerpt: SourceSpan
    rank: int
    affinity: float
    coverage: tuple[float, ...]
    size: int
    text: str


class EvidenceBudget:
    """Rank feasible excerpts within an archive already scoped by the caller."""

    def __init__(self, archive, question, asker, shown, count):
        self.archive = archive
        self.transcript = archive.transcript
        weights = self.transcript.term_weights
        groups = facets(question)
        all_words = groups[0] & weights.keys()
        alternatives = [terms(value) & all_words for value in [*FOR.split(question, maxsplit=4), *LITERAL.findall(question)]]
        slices = dict.fromkeys(frozenset(group & all_words) for group in [*groups[1:], *alternatives]
                               if 2 <= len(group & all_words) < len(all_words))
        self.groups = [frozenset(all_words), *list(slices)[:4]] if all_words else []
        self.totals = tuple(self.mass(group) or 1.0 for group in self.groups)
        self.relations = set(requested(question))
        self.asker = asker if FIRST_PERSON.search(question) else None
        self.count = count
        visible = [self.features(text)[1] for text in shown]
        self.coverage = tuple(max((value[index] for value in visible), default=0)
                              for index in range(len(self.groups)))

    def mass(self, words):
        weights = self.transcript.term_weights
        return sum(weights[word] for word in sorted(words))

    def features(self, text):
        tokens = terms(text)
        focus = tuple(self.mass(group & tokens) / total for group, total in zip(self.groups, self.totals, strict=True))
        relation = self.relations.intersection(source_relations(text)) if self.relations else set()
        multiplier = 1.0 if relation or not self.relations else 0.70
        return focus, tuple(multiplier * value for value in focus)

    def options(self, nodes):
        if not self.groups:
            return ()
        options = []
        for rank, node in enumerate(nodes, 1):
            message = self.transcript.by_node[node]
            atoms = spans(message)
            eligible = []
            for index, span in enumerate(atoms):
                elementary, coverage = self.features(span.quote)
                if not any(elementary):
                    continue
                if index and STARTS_WITH_REFERENCE.search(span.quote):
                    start = atoms[index - 1].start
                    if span.end - start <= MAX_ATOM * 2:
                        span = SourceSpan(message, start, span.end)
                        elementary, coverage = self.features(span.quote)
                rank_credit = 0.24 / (1 + rank / 45)
                author = 0.12 * bool(self.asker and message.author == self.asker)
                affinity = (0.45 * elementary[0] + 0.36 * max(coverage) + 0.12 * max(elementary)
                            + rank_credit + author)
                text = span.render()
                size = self.count([text])
                eligible.append(Option(span, rank, affinity, coverage, size, text))
            options.extend(sorted(eligible, key=lambda item: (-item.affinity, item.excerpt.start))[:2])
        return tuple(options)

    def pack(self, prefix, options, budget, *, balanced):
        """Use the same relevance score and span pool in both comparison arms."""
        before = self.count(prefix)
        output, selected = list(prefix), []
        room = budget
        taken = set()
        coverage = list(self.coverage)
        scopes = Counter()
        while len(selected) < MAX_SOURCES and room > 0:
            def utility(item):
                marginal = 0.0
                if balanced:
                    gained = sum(max(0, new - old) for new, old in zip(item.coverage, coverage, strict=True))
                    scope = self.archive.membership[item.excerpt.message.node]
                    marginal = 0.8 * gained / len(coverage) + 0.12 / (1 + scopes[scope])
                return (item.affinity + marginal) / max(1, item.size) ** 0.30

            candidates = [item for item in options if item.excerpt.message.node not in taken and item.size <= room + 4]
            candidates.sort(key=lambda item: (-utility(item), item.rank, item.excerpt.start))
            for item in candidates:
                size = self.count([*output, item.text]) - before
                if size > budget:
                    continue
                output.append(item.text)
                selected.append(item)
                node = item.excerpt.message.node
                taken.add(node)
                scopes[self.archive.membership[node]] += 1
                coverage = [max(old, new) for old, new in zip(coverage, item.coverage, strict=True)]
                room = budget - size
                break
            else:
                break
        return {"context": output, "new_nodes": [item.excerpt.message.node for item in selected],
                "extra_tokens": self.count(output) - before}
