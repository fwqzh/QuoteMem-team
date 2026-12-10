"""Find later archival messages linked to the wording of a visible source."""

from collections import defaultdict
from functools import lru_cache
from math import log1p

from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_decision_contrast import revision_cue
from examples.groupmem_decision_timeline import CHANGE_NOISE
from examples.groupmem_phase_revisions import PhaseRevisions
from examples.groupmem_source_spans import BOUNDARY, normalized_label
from quotemem_team.search import terms


NOISE = SEARCH_NOISE | CHANGE_NOISE
ARMS = ("scope", "words", "phrases")


def subjects(text):
    """Collect unique content words and ordered pairs within each clause."""
    words, pairs = set(), set()
    for clause in BOUNDARY.split(text):
        content = [word for word in normalized_label(clause).split()
                   if word not in NOISE and len(word) >= 2 and any(char.isalpha() for char in word)]
        words.update(content)
        pairs.update((left, right) for left, right in zip(content, content[1:]) if left != right)
    return words, pairs


class SubjectLinks:
    """Keep links within a declared discussion phase or its declared revisions."""

    def __init__(self, archive):
        self.transcript = archive.transcript
        roots = PhaseRevisions(archive).membership
        self.membership = {node: roots.get(scope, scope) for node, scope in archive.membership.items()}
        self.groups = defaultdict(list)
        for node, root in self.membership.items():
            self.groups[root].append(self.transcript.by_node[node])
        self.scope_index = lru_cache(maxsize=None)(self._index_scope)
        self.change = {}

    def _index_scope(self, root):
        messages = self.groups[root]
        ceiling = min(32, max(8, len(messages) // 8))
        words, pairs = defaultdict(list), defaultdict(list)
        for message in messages:
            vocabulary, collocations = subjects(message.text)
            for word in vocabulary:
                words[word].append(message)
            for pair in collocations:
                pairs[pair].append(message)
            self.change[message.node] = revision_cue(message.text)
        return tuple({key: rows for key, rows in bank.items() if 2 <= len(rows) <= ceiling}
                     for bank in (words, pairs))

    def rank(self, question, packets, visible, *, limit=100):
        """Match whole-archive subjects using only source text already shown to the caller."""
        focus = terms(question) - NOISE
        weights = self.transcript.term_weights
        anchors = {}
        for packet in packets:
            node = packet["node"]
            vocabulary, pairs = subjects(packet["body"])
            overlap = vocabulary & focus
            weight = sum(weights.get(word, 0.0) for word in sorted(overlap))
            if weight > 0 and (node not in anchors or weight > anchors[node][0]):
                anchors[node] = (weight, vocabulary, pairs)
        ordered = sorted(anchors, key=lambda node: (-anchors[node][0], node))[:12]
        lexical = self.transcript.scores(focus)
        scores = {arm: {} for arm in ARMS}
        earliest = {}
        for node in ordered:
            anchor = self.transcript.by_node[node]
            root = self.membership[node]
            earliest[root] = min(earliest.get(root, anchor.time), anchor.time)
            word_index, phrase_index = self.scope_index(root)
            strength, vocabulary, pairs = anchors[node]
            size = len(self.groups[root])
            for arm, keys, index in (("words", vocabulary, word_index), ("phrases", pairs, phrase_index)):
                matched = defaultdict(list)
                for key in sorted(keys & index.keys()):
                    postings = index[key]
                    focused = bool(focus.intersection(key)) if arm == "phrases" else key in focus
                    rarity = log1p(size / len(postings)) * (1.5 if focused else 1)
                    for message in postings:
                        if message.node not in visible and message.time > anchor.time:
                            matched[message.node].append(rarity)
                for target, matches in matched.items():
                    if arm == "words" and len(matches) < 2:
                        continue
                    score = sum(sorted(matches, reverse=True)[:3])
                    score += 0.25 * (strength + lexical.get(target, 0)) + float(self.change[target])
                    scores[arm][target] = max(scores[arm].get(target, 0), score)

        for root, after in earliest.items():
            for message in self.groups[root]:
                node = message.node
                if node not in visible and message.time > after and lexical.get(node):
                    scores["scope"][node] = lexical[node] + float(self.change[node])
        return {arm: sorted(values, key=lambda node: (-values[node], node))[:limit]
                for arm, values in scores.items()}, ordered
