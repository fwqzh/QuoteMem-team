"""Follow original reply and exact subject links between complementary source facts."""

from collections import defaultdict
from dataclasses import dataclass
import re

from examples.groupmem_bridges import DATE_EVIDENCE, DATE_QUESTION, OWNER_EVIDENCE, OWNER_QUESTION, SEARCH_NOISE
from examples.groupmem_evidence_paths import EvidencePaths
from examples.groupmem_source_spans import MONTH_DATE, facets
from examples.groupmem_updates import COMMIT, REVISION, TENTATIVE, update_query
from quotemem_team.search import terms


WORD = re.compile(r"[^\W_]+(?:[-_/][^\W_]+)*", re.UNICODE)
BEAM_WIDTH = 18
SEED_LIMIT = 8
KEYS_PER_SOURCE = 6
MAX_KEY_MATCHES = 32


def source_keys(text):
    """Use literal adjacent tokens, excluding common and all-numeric boundaries."""
    matches = list(WORD.finditer(text))
    for length in (2, 3):
        for offset in range(len(matches) - length + 1):
            adjacent = matches[offset:offset + length]
            if any(not re.fullmatch(r"[^\S\r\n]+", text[left.end():right.start()])
                   for left, right in zip(adjacent, adjacent[1:])):
                continue
            key = tuple(match.group().casefold() for match in adjacent)
            if all(word not in SEARCH_NOISE and any(char.isalpha() for char in word)
                   for word in (key[0], key[-1])):
                yield key


@dataclass(frozen=True)
class Path:
    nodes: tuple[str, ...]
    links: tuple[str, ...] = ()


class PhrasePaths:
    """Rerank paths inside a single caller-scoped source index."""

    def __init__(self, transcript):
        self.transcript = transcript
        self.explicit = EvidencePaths(transcript)
        by_phrase = defaultdict(list)
        for message in transcript.by_node.values():
            for key in set(source_keys(message.text)):
                combined = by_phrase[key]
                if len(combined) <= MAX_KEY_MATCHES:
                    combined.append(message.node)
        self.by_phrase = {key: nodes for key, nodes in by_phrase.items() if 2 <= len(nodes) <= MAX_KEY_MATCHES}
        self.keys = defaultdict(list)
        for key, nodes in sorted(self.by_phrase.items(),
                                 key=lambda item: (-(len(item[0]) - 2) * 8 + len(item[1]), item[0])):
            for node in nodes:
                if len(self.keys[node]) < KEYS_PER_SOURCE:
                    self.keys[node].append(key)

    def _links(self, node, body, relevance):
        message = self.transcript.by_node[node]
        paths = {}
        parent = self.explicit.parent.get(node)
        if parent:
            paths[parent.node] = "reply"
        children = sorted(self.explicit.children.get(node, ()),
                          key=lambda child: (-relevance(child.node), child.node))
        for child in children[:8]:
            paths.setdefault(child.node, "reply")
        # Words from an unseen portion of a visible excerpt cannot start a lexical link.
        shown = None if body is None else set(source_keys(body))
        for key in self.keys.get(node, ()):
            if shown is not None and key not in shown:
                continue
            for target in self.by_phrase[key]:
                if target != node:
                    paths.setdefault(target, " ".join(key))
        return sorted(paths.items(), key=lambda row: (-(relevance(row[0]) + 0.2 * (row[1] == "reply")), row[0]))[:16]

    def rank(self, question, visible, excluded=()):
        """Join source evidence that covers distinct parts of a question."""
        groups = facets(question)
        query, fields = groups[0], groups[1:]
        index = self.transcript
        weights = index.term_weights
        if not query & weights.keys():
            return ()
        visible = {node: text for node, text in visible.items() if node in index.by_node}
        unavailable = set(excluded) - visible.keys()
        lexical = index.scores(query)
        tagged_date = bool(DATE_QUESTION.search(question))
        tagged_owner = bool(OWNER_QUESTION.search(question))
        change = update_query(question)

        def mass(words):
            return sum(weights[word] for word in sorted(words & weights.keys()))

        whole = mass(query)
        denominators = [(field, mass(field)) for field in fields if mass(field)]
        attributes = {}

        def facts(node):
            if node not in attributes:
                message = index.by_node[node]
                text = visible.get(node, message.text)
                hit = terms(text) & query
                cue = 0.28 * (tagged_date and bool(DATE_EVIDENCE.search(text) or MONTH_DATE.search(text)))
                cue += 0.28 * (tagged_owner and bool(OWNER_EVIDENCE.search(text)))
                confirmed = bool(COMMIT.search(text) and not TENTATIVE.search(text))
                cue += 0.25 * (change and confirmed and bool(REVISION.search(text)))
                attributes[node] = hit, cue, confirmed
            return attributes[node]

        def relevance(node):
            hit, cue, _ = facts(node)
            return mass(hit) / whole + cue

        def score(path):
            matched = [facts(node)[0] for node in path.nodes]
            covered = frozenset().union(*matched)
            distinct = (mass(covered) - max(map(mass, matched))) / whole
            distributed = 0.0
            if denominators:
                distributed = sum(mass(covered & field) / total for field, total in denominators) / len(denominators)
            leaves = [node for node in path.nodes if node not in visible]
            carrier = max((facts(node)[1] for node in leaves), default=0.0)
            chronology = 0.0
            if change and len(path.nodes) > 1:
                first, last = (index.by_node[node] for node in (path.nodes[0], path.nodes[-1]))
                chronology = 0.17 * (last.time > first.time and facts(last.node)[2])
            return (mass(covered) / whole + 0.5 * distinct + 0.3 * distributed + carrier
                    + chronology + 0.08 * path.links.count("reply") - 0.10 * max(0, len(leaves) - 1))

        shown = sorted(visible, key=lambda node: (-relevance(node), node))[:SEED_LIMIT]
        fresh = sorted(lexical, key=lambda node: (-lexical[node], node))
        fresh = [node for node in fresh if node not in visible and node not in unavailable][:SEED_LIMIT]
        beam = [Path((node,)) for node in [*shown, *fresh] if facts(node)[0]]
        ranked = {}
        for _ in range(2):
            extended = []
            for path in beam:
                leaf = path.nodes[-1]
                for target, link in self._links(leaf, visible.get(leaf), relevance):
                    if target in path.nodes or target in unavailable:
                        continue
                    if link != "reply" and path.links and link == path.links[-1]:
                        continue
                    candidate = Path((*path.nodes, target), (*path.links, link))
                    extended.append((score(candidate), candidate))
            beam = []
            for value, path in sorted(extended, key=lambda row: (-row[0], row[1].nodes, row[1].links)):
                if len(beam) >= BEAM_WIDTH:
                    break
                if any(older.nodes[-1] == path.nodes[-1] for older in beam):
                    continue
                beam.append(path)
                if path.nodes[-1] not in visible and (path.nodes[-1] not in ranked or value > ranked[path.nodes[-1]][0]):
                    ranked[path.nodes[-1]] = value, path
        return tuple(path for _, path in sorted(ranked.values(), key=lambda row: (-row[0], row[1].nodes)))
