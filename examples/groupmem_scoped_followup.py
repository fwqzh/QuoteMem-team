"""Search for the missing part of a question around already opened originals."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from examples.groupmem_bridges import DATE_EVIDENCE, DATE_QUESTION, OWNER_EVIDENCE, OWNER_QUESTION, SEARCH_NOISE
from examples.groupmem_episode_index import FIRST_PERSON
from examples.groupmem_source_spans import MONTH_DATE
from examples.groupmem_updates import update_query
from quotemem_team.search import terms


WINDOW = timedelta(hours=36)
MAX_ANCHORS = 8
MAX_THREAD_DEPTH = 3


@dataclass(frozen=True)
class Followup:
    node: str
    anchor: str
    path: str
    missing_terms: tuple[str, ...]


class ScopedFollowups:
    """Rank reply and time-linked originals within the supplied conversation archive."""

    def __init__(self, episodes):
        self.episodes = episodes
        self.index = episodes.transcript
        self.stamps = {key: tuple(item.time for item in episode.messages)
                       for key, episode in episodes.episodes.items()}
        self.scope_words = {key: terms(episode.phase) | terms(episode.topic) | terms(episode.channel)
                            for key, episode in episodes.episodes.items()}

    def _thread(self, anchor, key):
        index = self.index
        frontier = [anchor]
        reached = {anchor.node: 0}
        for depth in range(1, MAX_THREAD_DEPTH + 1):
            next_frontier = []
            for item in frontier:
                parent = index.by_node.get(item.parent)
                children = [child for child in index.children[item.node] if child.time > item.time]
                neighbors = [parent, *children] if parent is not None and parent.time < item.time else children
                for neighbor in neighbors:
                    if neighbor.node in reached or self.episodes.membership[neighbor.node] != key:
                        continue
                    reached[neighbor.node] = depth
                    next_frontier.append(neighbor)
            if not next_frontier:
                break
            frontier = next_frontier
        del reached[anchor.node]
        return reached

    def _related(self, anchor, key, subject):
        stamps = self.stamps[key]
        window_start, window_end = anchor.time - WINDOW, anchor.time + WINDOW
        start, end = bisect_left(stamps, window_start), bisect_right(stamps, window_end)
        thread = self._thread(anchor, key)
        options = {node: ("reply", depth) for node, depth in thread.items()}
        for item in self.episodes.episodes[key].messages[start:end]:
            options.setdefault(item.node, ("window", 0))
        for word in subject:
            for node in self.index.postings[word]:
                if self.episodes.membership[node] == key:
                    options.setdefault(node, ("subject", 0))
        return options

    def rank(self, question, asker, opened, visible, *, limit=26):
        """Return a matched question-only and missing-evidence ranking of the same pool."""
        index = self.index
        query = terms(question) - SEARCH_NOISE
        anchors = [index.by_node[node] for node in dict.fromkeys(opened) if node in visible and node in index.by_node]
        if not query or not anchors or limit <= 0:
            return [], []
        anchors.sort(key=lambda item: -len(item.words & query))
        current = update_query(question)
        date_question = bool(DATE_QUESTION.search(question))
        owner_question = bool(OWNER_QUESTION.search(question))
        personal = bool(asker and FIRST_PERSON.search(question))
        weights = index.term_weights
        control, conditioned = {}, {}

        def mass(words):
            return sum(weights[word] for word in sorted(words) if word in weights)

        for anchor_rank, anchor in enumerate(anchors[:MAX_ANCHORS]):
            key = self.episodes.membership[anchor.node]
            focus = query - self.scope_words[key] or query
            missing = focus - anchor.words
            target = missing or focus
            length = max(1.0, mass(target))
            subject = [word for word in anchor.words - query - self.scope_words[key] - SEARCH_NOISE
                       if len(word) >= 4 and 2 <= len(index.postings[word]) <= 150]
            subject = frozenset(sorted(subject, key=lambda word: (-weights[word], word))[:8])
            anchor_match = mass(anchor.words & focus) / max(1.0, mass(focus))
            for node, (path, depth) in self._related(anchor, key, subject).items():
                if node in visible:
                    continue
                item = index.by_node[node]
                common = item.words & focus
                bridged = item.words & subject
                if not common and not bridged and path != "reply":
                    continue
                score = mass(common) * index.length_weights[node]
                if node not in control or score > control[node][0]:
                    control[node] = (score, Followup(node, anchor.node, path, ()))
                novelty = item.words & target
                gap = abs(item.time - anchor.time) / WINDOW
                support = 0.36 / depth if depth else 0.14 / (1 + gap)
                cue = 0.14 * (date_question and bool(DATE_EVIDENCE.search(item.text) or MONTH_DATE.search(item.text)))
                cue += 0.14 * (owner_question and bool(OWNER_EVIDENCE.search(item.text)))
                cue += 0.15 * (personal and item.author == asker)
                if current:
                    cue += 0.17 * (item.time > anchor.time and (item.committed or item.revision) and not item.tentative)
                    cue -= 0.13 * item.tentative
                priority = (mass(novelty) / length + 0.22 * anchor_match + support + cue
                            + 0.18 * min(1.0, mass(bridged) / 12) - 0.013 * anchor_rank)
                if node not in conditioned or priority > conditioned[node][0]:
                    matched = tuple(sorted(novelty & missing))
                    conditioned[node] = (priority, Followup(node, anchor.node, path, matched))

        def ranked(entries):
            return [row[1] for row in sorted(entries.values(), key=lambda row: (-row[0], row[1].node))[:limit]]

        return ranked(control), ranked(conditioned)
