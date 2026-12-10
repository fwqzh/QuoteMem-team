"""Compile a question-local view of original evidence by discussion and decision state."""

from collections import defaultdict
from dataclasses import dataclass
import re

from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_paths import FIRST_PERSON
from examples.groupmem_relation_index import OPEN, requested, source_relations
from examples.groupmem_relation_index_trial import checked_excerpt
from examples.groupmem_source_spans import SourceSpan, normalized_label, spans
from examples.groupmem_updates import COMMIT, QUERY_NOISE, REVISION, TENTATIVE, update_query
from quotemem_team.search import terms


CAP = 1550
MAX_SOURCES = 9
MARGIN = 0.40
SPAN_HEADER = re.compile(r" / Msg_\d+ / chars \d+:\d+\]$")
UPDATE = re.compile(r"\b(?:new plan|updated plan|instead|replace[sd]?|no longer|supersed\w*)\b", re.I)
REPLACES = re.compile(r"\b(?:replace[sd]|supersed(?:e[sd]?|ing)|no longer)\b", re.I)
REQUEST = re.compile(r"\b(?:please (?:confirm|name|decide|approve)|needs? (?:a|an) (?:decision|owner|approval))\b", re.I)


def status(text):
    """Describe the visible wording without inferring that a change was adopted."""
    if text.rstrip().endswith("?") or OPEN.search(text) or REQUEST.search(text):
        return "open request"
    if TENTATIVE.search(text):
        return "proposal or condition"
    if UPDATE.search(text) or REVISION.search(text):
        return "states a change"
    if COMMIT.search(text):
        return "states a commitment"
    return "statement"


@dataclass(frozen=True)
class Card:
    span: SourceSpan
    scope: tuple
    state: str
    relevance: float


class ScopedReader:
    """Use only source intervals visible in the ordinary reader input."""

    def __init__(self, episodes):
        self.episodes = episodes
        self.transcript = episodes.transcript
        self.resolve = ReviewSources(episodes)
        self.ranges = {}
        self.atoms = {}
        self.scope_terms = {key: terms(" ".join(key[:3])) for key in episodes.episodes}

    def displayed(self, passages):
        visible = {}
        for passage in passages:
            header = passage.split("\n", 1)[0]
            if SPAN_HEADER.search(header):
                source, _ = checked_excerpt(passage, self.episodes)
                tail = header.rsplit(" / ", 1)[1].removeprefix("chars ").removesuffix("]")
                low, high = map(int, tail.split(":"))
                visible[source.node, low, high] = SourceSpan(source, low, high)
                continue
            for part in self.resolve.packets([passage]):
                source = self.transcript.by_node[part["node"]]
                key = (source.node, part["body"])
                if key not in self.ranges:
                    fragment = r"\s+".join(re.escape(word) for word in part["body"].split())
                    match = re.search(fragment, source.text)
                    if match is None:
                        raise ValueError(f"Displayed text did not resolve against {source.node}")
                    self.ranges[key] = match.span()
                low, high = self.ranges[key]
                visible[source.node, low, high] = SourceSpan(source, low, high)
        return tuple(visible.values())

    def candidates(self, question, asker, passages):
        wanted = set(requested(question))
        if not wanted:
            return (), False
        displayed = self.displayed(passages)
        weights = self.transcript.term_weights
        query = (terms(question) - SEARCH_NOISE - QUERY_NOISE) & weights.keys()
        if len(query) < 2:
            return (), False
        phrase = f" {normalized_label(question)} "
        scopes = {self.episodes.membership[span.message.node] for span in displayed}
        named = {scope for scope in scopes if any(
            len(terms(label)) >= 2 and f" {normalized_label(label)} " in phrase for label in scope[:3] if label)}
        weights_total = sum(weights[word] for word in sorted(query))
        unique = {}
        for interval in displayed:
            message = interval.message
            scope = self.episodes.membership[message.node]
            if named and scope not in named:
                continue
            if message.node not in self.atoms:
                self.atoms[message.node] = spans(message)
            residual = query - self.scope_terms[scope] or query
            for atom in self.atoms[message.node]:
                low, high = max(interval.start, atom.start), min(interval.end, atom.end)
                if high - low < 24:
                    continue
                source = SourceSpan(message, low, high)
                words = terms(source.quote)
                overlap = words & residual
                if not overlap:
                    continue
                relation = wanted & set(source_relations(source.quote))
                state = status(source.quote)
                score = 2.4 * sum(weights[word] for word in sorted(overlap)) / weights_total
                score += 0.34 * bool(relation) + 0.13 * bool(asker == message.author and FIRST_PERSON.search(question))
                if update_query(question):
                    score += 0.25 * (state == "states a change")
                    score -= 0.15 * (state in {"open request", "proposal or condition"})
                key = message.node, low, high
                unique[key] = Card(source, scope, state, score)
        return tuple(unique.values()), bool(named)

    def focus(self, question, asker, passages, count):
        pool, named = self.candidates(question, asker, passages)
        by_scope = defaultdict(list)
        for card in sorted(pool, key=lambda entry: (-entry.relevance, entry.span.message.node, entry.span.start)):
            by_scope[card.scope].append(card)

        def strength(scope):
            unique = {}
            for card in by_scope[scope]:
                unique.setdefault(card.span.message.node, card.relevance)
            leaders = list(unique.values())[:3]
            return leaders[0] + 0.32 * sum(leaders[1:])

        ranked = sorted(by_scope, key=lambda scope: (-strength(scope), scope))
        minimum_gap = MARGIN / 2 if named else MARGIN
        if not ranked or (len(ranked) > 1 and strength(ranked[0]) - strength(ranked[1]) < minimum_gap):
            return None
        scope = ranked[0]
        pool = by_scope[scope]
        if len({card.span.message.node for card in pool}) < 2:
            return None

        def can_replace(earlier, later):
            left, right = earlier.span.message, later.span.message
            subject = (terms(earlier.span.quote) & terms(later.span.quote)) - SEARCH_NOISE - QUERY_NOISE
            return (right.parent == left.node and right.time > left.time
                    and later.state == "states a change" and REPLACES.search(later.span.quote) and len(subject) >= 2)

        labels = " / ".join(dict.fromkeys(value for value in scope[1:3] if value))

        def render(entry, annotation):
            extra = f"\nDiscussion: {labels}" if labels else ""
            return f"{entry.span.render()}{extra}\nSource wording: {annotation}"

        own, selected = [], []
        seen = set()
        for entry in pool:
            span = entry.span
            node = span.message.node
            if node in seen:
                continue
            piece = render(entry, entry.state)
            if count([*own, piece]) <= CAP:
                own.append(piece)
                selected.append(entry)
                seen.add(node)
            if len(own) == MAX_SOURCES:
                break
        superseded = {earlier.span.message.node for later in selected for earlier in selected
                      if can_replace(earlier, later)}
        if superseded:
            annotated = [render(entry, "earlier wording explicitly revised in a displayed reply"
                                if entry.span.message.node in superseded else entry.state) for entry in selected]
            if count(annotated) <= CAP:
                own = annotated
        return {"scope": list(scope), "cards": own, "source_ids": sorted(seen),
                "named_scope": named, "support_tokens": count(own)} if len(own) >= 2 else None
