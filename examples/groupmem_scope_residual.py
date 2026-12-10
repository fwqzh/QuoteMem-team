"""Route across discussions and search for the requested detail within each one."""

from collections import Counter, defaultdict
from dataclasses import dataclass
import re

from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_episode_index import GENERIC_LABEL, normalized
from quotemem_team.search import terms


LABEL_TOKEN = re.compile(r"\w+|&")
LIMIT = 3


@dataclass(frozen=True)
class ScopeQuery:
    key: tuple
    question: str
    removed: tuple[str, ...]
    nodes: tuple[str, ...]


def remove_titles(question, titles):
    tokens = list(LABEL_TOKEN.finditer(question))
    words = [token.group().casefold().replace("&", "and") for token in tokens]
    found = []
    for title in sorted(set(titles), key=lambda label: (-len(label.split()), label)):
        pieces = title.split()
        if len(set(pieces) - GENERIC_LABEL - SEARCH_NOISE) < 2 or len(pieces) > len(words):
            continue
        for start in range(len(words) - len(pieces) + 1):
            end = start + len(pieces)
            if words[start:end] == pieces:
                found.append((tokens[start].start(), tokens[end - 1].end(), title))
                words[start:end] = [None] * len(pieces)
    if not found:
        return question, ()
    residual = question
    for start, end, _ in sorted(found, reverse=True):
        residual = residual[:start] + " " + residual[end:]
    residual = " ".join(residual.split())
    if len(terms(residual) - SEARCH_NOISE) < 2:
        return question, ()
    return residual, tuple(sorted({title for _, _, title in found}))


class ScopeResidual:
    """Use existing discussion labels and source votes to open complete topics."""

    def __init__(self, archive):
        self.group = {}
        self.scope = defaultdict(list)
        self.titles = defaultdict(set)
        self.phases = defaultdict(set)
        self.topics = defaultdict(set)
        for episode in archive.episodes.values():
            key = episode.channel, episode.topic or episode.phase
            for message in episode.messages:
                self.group[message.node] = key
                self.scope[key].append(message.node)
            channel, phase, topic = map(normalized, (episode.channel, episode.phase, episode.topic))
            self.titles[key].update(label for label in (channel, phase, topic) if label)
            if len(terms(phase) - GENERIC_LABEL - SEARCH_NOISE) >= 2:
                self.phases[key].add(phase)
            if len(terms(topic) - GENERIC_LABEL - SEARCH_NOISE) >= 2:
                self.topics[key].add(topic)

    def queries(self, question, opened, events, visible):
        votes = Counter()
        for lane, weight in ((opened, 2), (events[:48], 1)):
            for rank, node in enumerate(dict.fromkeys(lane), 1):
                if node in self.group:
                    votes[self.group[node]] += weight / (8 + rank)
        phrase = " " + normalized(question) + " "

        def match(labels):
            return max((len(label.split()) for label in labels if f" {label} " in phrase), default=0)

        def priority(key):
            return -match(self.phases[key]), -match(self.topics[key]), -votes[key], key

        keys = sorted(self.scope, key=priority)
        result = []
        for key in keys:
            phase, topic, mass, _ = priority(key)
            if not (phase or topic or mass):
                continue
            nodes = tuple(node for node in self.scope[key] if node not in visible)
            if nodes:
                residual, dropped = remove_titles(question, self.titles[key])
                result.append(ScopeQuery(key, residual, dropped, nodes))
            if len(result) == LIMIT:
                break
        return tuple(result)
