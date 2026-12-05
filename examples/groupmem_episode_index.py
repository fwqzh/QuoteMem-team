"""Index conversation episodes and their original evidence before reading questions."""

from collections import Counter, defaultdict
from dataclasses import dataclass
import re

from examples.groupmem_bridges import DATE_EVIDENCE, DATE_QUESTION, OWNER_EVIDENCE, OWNER_QUESTION, SEARCH_NOISE
from examples.groupmem_updates import TranscriptIndex, update_query
from quotemem_team.search import terms


FIRST_PERSON = re.compile(r"\b(?:i|me|my|mine)\b", re.I)
GENERIC_LABEL = frozenset({"phase", "program", "project", "design", "risk", "planning", "process", "review", "define"})


def normalized(value):
    return " ".join(re.findall(r"\w+", value.casefold().replace("&", " and ")))


@dataclass(frozen=True)
class Episode:
    channel: str
    phase: str
    topic: str
    messages: tuple


class EpisodeIndex:
    """Precompute channel-day groups and optionally declared work-phase groups."""

    def __init__(self, transcripts, *, declared=False):
        self.transcript = TranscriptIndex(transcripts)
        self.declared = declared
        labels = {}
        if declared:
            labels = {row["msg_node"]: (row.get("phase_name") or "", row.get("topic") or "")
                      for rows in transcripts.values() for row in rows}
        grouped = defaultdict(list)
        for item in self.transcript.by_node.values():
            phase, topic = labels.get(item.node, ("", ""))
            partition = "" if phase else item.timestamp[:10]
            grouped[item.channel, phase, topic, partition].append(item)
        self.episodes = {key: Episode(key[0], key[1], key[2], tuple(rows))
                         for key, rows in grouped.items()}
        self.membership = {item.node: key for key, episode in self.episodes.items() for item in episode.messages}
        self.phase_labels = {key: normalized(episode.phase) for key, episode in self.episodes.items() if episode.phase}
        self.topic_labels = {key: normalized(episode.topic) for key, episode in self.episodes.items() if episode.topic}
        self.channel_labels = {key: normalized(episode.channel) for key, episode in self.episodes.items()}

    def scope(self, question, initial, scores):
        phrase = " " + normalized(question) + " "
        ranking = Counter()
        for rank, ref in enumerate(sorted(scores, key=lambda ref: (-scores[ref], ref))[:72]):
            ranking[self.membership[ref]] += 1 / (1 + rank / 10)
        for ref in sorted(self.transcript.passage_nodes(initial)):
            ranking[self.membership[ref]] += 0.55
        named = {key for key, label in self.phase_labels.items()
                 if len(terms(label)) >= 2 and terms(label) - GENERIC_LABEL and f" {label} " in phrase}
        matching = named or set(ranking)
        for key in matching:
            if (label := self.topic_labels.get(key)) and f" {label} " in phrase:
                ranking[key] += 1.3
            if (label := self.channel_labels[key]) and f" {label} " in phrase:
                ranking[key] += 1.7
        return sorted(matching, key=lambda key: (-ranking[key], key))[:3], bool(named)

    def retrieve(self, question, asker, initial, *, limit=24):
        """Search within likely episodes while preserving authors, time and reply roots."""
        index = self.transcript
        query = terms(question) - SEARCH_NOISE
        if not query:
            return [], False
        scores = index.scores(query)
        scopes, named = self.scope(question, initial, scores)
        if not scopes:
            return [], False
        focused = DATE_EVIDENCE if DATE_QUESTION.search(question) else (
            OWNER_EVIDENCE if OWNER_QUESTION.search(question) else None)
        revision = update_query(question)
        first_person = bool(asker and FIRST_PERSON.search(question))
        anchor = index.passage_nodes(initial)
        queues = []
        for key in scopes:
            episode = self.episodes[key]
            names = terms(episode.phase) | terms(episode.topic) | terms(episode.channel)
            residual = query - names or query
            max_score = max((scores.get(m.node, 0) for m in episode.messages), default=0) or 1
            near = {item.node for source in anchor if self.membership[source] == key
                    for item in index.neighbors(index.by_node[source])}
            recency = {item.node: n / len(episode.messages) for n, item in enumerate(episode.messages, 1)}

            def rank(item):
                lexical = scores.get(item.node, 0) / max_score
                content = len(item.words & residual) / len(residual)
                authored = 0.36 * (first_person and item.author == asker)
                cue = 0.22 * bool(focused and focused.search(item.text))
                current = (0.27 * item.revision + 0.18 * item.committed + 0.19 * recency[item.node]
                           - 0.12 * (item.tentative and not item.committed)) if revision else 0
                return -(lexical + content + authored + cue + current + 0.18 * (item.node in near)), item.node

            new = index.unseen((m.node for m in episode.messages), initial)
            queues.append(sorted(new, key=rank)[:limit])
        by_source = []
        for n in range(limit):
            for queue in queues:
                if n < len(queue):
                    by_source.append(queue[n])
        return by_source[:limit], named

    def render(self, item):
        episode = self.episodes[self.membership[item.node]]
        raw = item.render()
        return f"Phase: {episode.phase} | Topic: {episode.topic}\n{raw}" if episode.phase else raw
