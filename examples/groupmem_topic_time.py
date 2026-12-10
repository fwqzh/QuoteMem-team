"""Retrieve original messages in topic-specific time windows induced by search hits."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from examples.groupmem_bridges import SEARCH_NOISE
from quotemem_team.search import terms


HOUR = timedelta(hours=1)
RADIUS = 12 * HOUR
MIN_SPAN = 2 * HOUR
MIN_DENSITY = 0.25
ANCHOR_LIMIT = 36


@dataclass(frozen=True)
class Interval:
    scope: tuple[str, str]
    begin: datetime
    end: datetime
    anchors: tuple[str, ...]


class TopicTime:
    """Work only inside a caller-scoped archive and preserve each original ID."""

    def __init__(self, archive):
        self.transcript = archive.transcript
        self.membership = {}
        groups = defaultdict(list)
        self.labels = {}
        for episode in archive.episodes.values():
            scope = (episode.channel, episode.topic or episode.phase)
            for message in episode.messages:
                self.membership[message.node] = scope
                groups[scope].append(message)
                self.labels[message.node] = terms(
                    f"{episode.channel} {episode.phase} {episode.topic} {message.author} {message.role}"
                )
        self.series = {}
        for scope, messages in groups.items():
            ordered = sorted(messages, key=lambda message: (message.time, message.node))
            self.series[scope] = (tuple(m.time for m in ordered), tuple(m.node for m in ordered))

    def anchors(self, question, *, opened=()):
        query = terms(question) - SEARCH_NOISE
        scores = self.transcript.scores(query)
        weights = self.transcript.term_weights

        def key(node):
            label = sum(weights[word] for word in sorted(query & self.labels[node] & weights.keys()))
            return -(scores[node] + 0.2 * label), node

        ranked = sorted(scores, key=key)[:ANCHOR_LIMIT]
        return tuple(dict.fromkeys([*(node for node in opened if node in self.membership), *ranked]))[:ANCHOR_LIMIT]

    def intervals(self, seeds):
        grouped = defaultdict(list)
        for node in dict.fromkeys(seeds):
            if node in self.membership:
                grouped[self.membership[node]].append(self.transcript.by_node[node])
        result = []
        for scope, hits in sorted(grouped.items()):
            cluster = []
            for hit in sorted(hits, key=lambda message: (message.time, message.node)):
                if cluster and hit.time - cluster[-1].time > RADIUS:
                    self._accept(result, scope, cluster)
                    cluster = []
                cluster.append(hit)
            self._accept(result, scope, cluster)
        return tuple(result)

    @staticmethod
    def _accept(result, scope, cluster):
        if len(cluster) < 2:
            return
        begin, end = cluster[0].time, cluster[-1].time
        if len(cluster) / (max(end - begin, MIN_SPAN) / HOUR) > MIN_DENSITY:
            result.append(Interval(scope, begin - RADIUS, end + RADIUS, tuple(hit.node for hit in cluster)))

    def pools(self, seeds, *, exclude=()):
        """Return matched full-topic and time-restricted candidate IDs."""
        windows = self.intervals(seeds)
        excluded = set(exclude)
        control, local = set(), set()
        for window in windows:
            stamps, nodes = self.series[window.scope]
            control.update(nodes)
            left = bisect_left(stamps, window.begin)
            right = bisect_right(stamps, window.end)
            local.update(nodes[left:right])
        return windows, control - excluded, local - excluded
