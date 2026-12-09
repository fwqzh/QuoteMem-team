"""Find enduring conversation subjects inside authorized project and phase boundaries."""

from collections import defaultdict
from dataclasses import dataclass
from math import ceil

import numpy as np

from examples.groupmem_scope_feedback import named_scopes


@dataclass(frozen=True)
class Discussion:
    scope: tuple
    rows: tuple[int, ...]


def _normalized(rows):
    norms = np.linalg.norm(rows, axis=1, keepdims=True)
    return rows / np.maximum(norms, 1e-12)


def _partition(vectors, count):
    """Assign each original to one semantic neighborhood for this archive snapshot."""
    center = _normalized(vectors.mean(axis=0, keepdims=True))[0]
    chosen = [int(np.argmax(vectors @ center))]
    similarity = vectors @ vectors[chosen[0]]
    for _ in range(1, count):
        similarity[chosen] = np.inf
        chosen.append(int(np.argmin(similarity)))
        similarity = np.maximum(similarity, vectors @ vectors[chosen[-1]])
    centers = vectors[chosen]
    for _ in range(6):
        classes = np.argmax(vectors @ centers.T, axis=1)
        for number in range(count):
            members = classes == number
            if np.any(members):
                centers[number] = _normalized(vectors[members].mean(axis=0, keepdims=True))[0]
    return classes


class DiscussionIndex:
    """Index topic-shared messages across time while retaining each original record."""

    def __init__(self, archive, nodes, vectors, *, target_size=30):
        if target_size < 1 or vectors.ndim != 2 or len(nodes) != len(vectors):
            raise ValueError("Expected one vector per original and a positive discussion size")
        if len(set(nodes)) != len(nodes) or set(nodes) != archive.transcript.by_node.keys():
            raise ValueError("Original IDs must cover the authorized archive exactly once")
        self.archive = archive
        self.nodes = tuple(nodes)
        self.vectors = _normalized(vectors)
        self.tracks = []
        self.by_node = {}
        grouped = defaultdict(list)
        for row, node in enumerate(nodes):
            grouped[archive.membership[node]].append(row)
        for scope, rows in sorted(grouped.items()):
            labels = _partition(self.vectors[rows], ceil(len(rows) / target_size))
            members = defaultdict(list)
            for group, row in zip(labels, rows, strict=True):
                members[int(group)].append(row)
            for track in members.values():
                track.sort(key=lambda row: (archive.transcript.by_node[nodes[row]].time, nodes[row]))
                group = Discussion(scope, tuple(track))
                self.tracks.append(group)
                self.by_node.update((nodes[row], group) for row in track)

    def history(self, anchor, *, as_of=None, follow_replies=False):
        """Open a chronological record with optional one-step reply context."""
        transcript = self.archive.transcript
        group = self.by_node[anchor]
        messages = (transcript.by_node[self.nodes[row]] for row in group.rows)
        originals = {m.node: m for m in messages if as_of is None or m.time <= as_of}
        if follow_replies:
            for m in tuple(originals.values()):
                related = [child for child in transcript.children.get(m.node, ()) if child.time > m.time]
                parent = transcript.by_node.get(m.parent)
                if parent is not None and parent.time < m.time:
                    related.append(parent)
                for item in related:
                    if self.archive.membership[item.node] == group.scope and (as_of is None or item.time <= as_of):
                        originals[item.node] = item
        return tuple(sorted(originals.values(), key=lambda m: (m.time, m.node)))

    def retrieve(self, question, query, seen, *, width=26):
        """Search the best-supported discussions and open their earliest-ranked originals."""
        if width < 1:
            raise ValueError("Expected a positive candidate width")
        direct_scores = self.vectors @ query
        declared = named_scopes(self.archive, question)
        seed = np.argsort(-direct_scores, kind="stable")
        direct = [self.nodes[row] for row in seed if self.nodes[row] not in seen][:width]
        topics = []
        for number, track in enumerate(self.tracks):
            if declared and track.scope not in declared:
                continue
            rows = np.asarray(track.rows)
            grades = direct_scores[rows]
            head = np.sort(grades)[-min(4, len(grades)):]
            strength = float((head[-1] + head.mean()) / 2)
            ranked = rows[np.argsort(-grades, kind="stable")]
            topics.append((-strength, number, ranked))
        topics.sort(key=lambda row: (row[0], row[1]))
        lanes = [[self.nodes[row] for row in r if self.nodes[row] not in seen][:width]
                 for _, _, r in topics[:5]]
        # Keep an archive-wide lane alongside the discussion-specific paths.
        mixed = []
        for i in range(width):
            if i < len(direct):
                mixed.append(direct[i])
            mixed.extend(lane[i] for lane in lanes if i < len(lane))
        return {"direct": direct, "discussion": list(dict.fromkeys(mixed))[:width]}
