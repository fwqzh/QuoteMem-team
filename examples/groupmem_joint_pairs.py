"""Retrieve pairs of original sources and score both voices together."""

from dataclasses import dataclass
from datetime import timedelta
from itertools import combinations

from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_evidence_paths import EvidencePaths
from examples.groupmem_source_spans import SourceSpan, spans
from quotemem_team.search import terms


BANK_LIMIT = 72
PAIR_LIMIT = 36
DISPLAY_LIMIT = 10
EXTRA_TOKENS = 1600
ADJACENT_TIME = timedelta(hours=12)
MAX_REFERENCE_MENTIONS = 32


@dataclass(frozen=True)
class Pair:
    earlier: str
    later: str
    relation: str

    @property
    def nodes(self):
        return self.earlier, self.later


class SourcePairs:
    """Compare replies, shared references and nearby complementary turns."""

    def __init__(self, archive, *, max_reference_mentions=MAX_REFERENCE_MENTIONS):
        self.archive = archive
        self.index = archive.transcript
        self.paths = EvidencePaths(self.index)
        admissible = {link for link, occurrences in self.paths.by_link.items()
                      if max_reference_mentions == 0 or len(occurrences) <= max_reference_mentions}
        self.artifacts = {node: admissible.intersection(links) for node, links in self.paths.links.items()}

    def candidates(self, question, dense, visible):
        focus = terms(question) - SEARCH_NOISE
        lexical = self.index.scores(focus)
        query_rank = sorted(lexical, key=lambda node: (-lexical[node], node))
        first = list(dict.fromkeys([*dense[:42], *query_rank[:18]]))
        # The flat and joint controls both receive any newly discovered neighbors.
        linked = [node for seed in first[:12]
                  for node, _ in self.paths.linked(self.index.by_node[seed], lexical)
                  if lexical.get(node)]
        bank = tuple(node for node in dict.fromkeys([*first, *linked, *dense])
                     if node not in visible)[:BANK_LIMIT]
        ranks = {node: n for n, node in enumerate(bank)}
        words = {node: self.index.by_node[node].words & focus for node in bank}
        pairs = []
        for left, right in combinations(bank, 2):
            a, b = sorted((self.index.by_node[left], self.index.by_node[right]),
                          key=lambda item: (item.time, item.node))
            if a.author == b.author:
                continue
            if self.paths.parent.get(b.node) == a:
                relation = "reply"
            elif self.artifacts[a.node] & self.artifacts[b.node]:
                relation = "shared_reference"
            elif (self.archive.membership[a.node] == self.archive.membership[b.node]
                  and b.time - a.time <= ADJACENT_TIME
                  and words[a.node] - words[b.node] and words[b.node] - words[a.node]):
                relation = "nearby_complementary"
            else:
                continue
            pairs.append(Pair(a.node, b.node, relation))
        weights = self.index.term_weights
        ordered = sorted(pairs, key=lambda pair: (
            -(sum(weights[term] for term in sorted(words[pair.earlier] | words[pair.later]))
              + int(pair.relation != "nearby_complementary")),
            sum(ranks[node] for node in pair.nodes), pair.nodes))
        return bank, tuple(ordered[:PAIR_LIMIT])

    def snippets(self, question, nodes):
        focus = terms(question) - SEARCH_NOISE
        weights = self.index.term_weights
        result = {}
        for node in nodes:
            message = self.index.by_node[node]
            candidates = spans(message)
            best = max(candidates, key=lambda span: (
                sum(weights[term] for term in sorted(terms(span.quote) & focus & weights.keys())), -span.start))
            # Both arm scores see the same bounded source excerpts.
            right = min(best.end, best.start + 156)
            result[node] = SourceSpan(message, best.start, right)
        return result


def rerank_text(span):
    return f"{span.message.author} ({span.message.role}): {span.quote}"


def priority(question, bank, pairs, excerpts, score):
    """Run the same ranker on each excerpt and both orders of each pair."""
    text = {node: rerank_text(span) for node, span in excerpts.items()}
    point = score(question, [text[node] for node in bank])
    flat = [node for _, node in sorted(zip(point, bank, strict=True), key=lambda item: -item[0])]
    rank = {node: i for i, node in enumerate(flat)}
    independent = sorted(pairs, key=lambda pair: (sum(rank[node] for node in pair.nodes), pair.nodes))
    if not pairs:
        return flat, independent, []
    prompts = [f"{text[a]}\n{text[b]}" for pair in pairs
               for a, b in (pair.nodes, tuple(reversed(pair.nodes)))]
    values = score(question, prompts)
    averaged = zip(pairs, ((a + b) / 2 for a, b in zip(values[::2], values[1::2], strict=True)), strict=True)
    ordered = sorted(averaged, key=lambda item: (-item[1], item[0].nodes))
    joint_rank = {pair: i for i, (pair, _) in enumerate(ordered)}
    independent_rank = {pair: i for i, pair in enumerate(independent)}
    joint = sorted(pairs, key=lambda pair: (
        -(0.65 / (4 + joint_rank[pair]) + 0.35 / (4 + independent_rank[pair])), pair.nodes))
    return flat, independent, joint


def pack(prefix, flat, ranked, archive, count):
    """Pack full supporting pairs atomically, then backfill with the same flat rank."""
    before = count(prefix)
    selected, accepted, context = [], [], list(prefix)

    def append(nodes):
        unseen = [node for node in nodes if node not in selected]
        if not unseen or len(selected) + len(unseen) > DISPLAY_LIMIT:
            return False
        added = [archive.transcript.by_node[node].render() for node in unseen]
        if count([*context, *added]) - before > EXTRA_TOKENS:
            return False
        selected.extend(unseen)
        context.extend(added)
        return True

    for pair in ranked:
        if append(pair.nodes):
            accepted.append(pair)
        if len(accepted) == 3:
            break
    for node in flat:
        if len(selected) == DISPLAY_LIMIT:
            break
        append((node,))
    return {"context": context, "new_nodes": selected, "extra_tokens": count(context) - before}, accepted
