"""Follow explicitly revised conversation phases to original sources."""

from collections import Counter, defaultdict
import re

from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_episode_index import GENERIC_LABEL, normalized
from examples.groupmem_updates import QUERY_NOISE, update_query
from quotemem_team.search import terms


REVISION = re.compile(r"\s+[-–—]\s+revision(?:\s+\d+)?$", re.I)
CHANGE_QUESTION = re.compile(r"\b(?:what changed|what replaced|replaced|switched|no longer|changed from)\b", re.I)
EARLIER = re.compile(r"\b(?:original|previous|earlier|initial|old) (?:plan|rule|decision|policy|strategy)\b", re.I)


class PhaseRevisions:
    """Connect archive labels within a channel and topic before reading questions."""

    def __init__(self, archive):
        self.archive = archive
        self.families = {}
        self.membership = {}
        roots, pending = {}, defaultdict(list)
        for scope, episode in archive.episodes.items():
            if not episode.phase:
                continue
            root_label = REVISION.sub("", episode.phase)
            key = (episode.channel, episode.topic, normalized(root_label))
            if root_label == episode.phase:
                roots[key] = scope
            else:
                pending[key].append(scope)
        for key in roots.keys() & pending.keys():
            root = roots[key]
            starts = archive.episodes[root].messages[0].time
            followups = tuple(sorted((scope for scope in pending[key]
                                      if archive.episodes[scope].messages[0].time > starts),
                                     key=lambda scope: (archive.episodes[scope].messages[0].time, scope)))
            if followups:
                self.families[root] = followups
                self.membership.update(dict.fromkeys((root, *followups), root))

    def route(self, question, opened):
        if not (update_query(question) or CHANGE_QUESTION.search(question)):
            return None
        phrase = f" {normalized(question)} "
        named = [scope for scope, label in self.archive.phase_labels.items()
                 if len(terms(label) - GENERIC_LABEL) >= 2 and f" {label} " in phrase]
        opened = tuple(dict.fromkeys(opened))
        weights = Counter()
        support = Counter()
        for rank, node in enumerate(opened):
            scope = self.archive.membership.get(node)
            if scope:
                family = self.membership.get(scope, scope)
                weights[family] += 1 / (1 + rank / 6)
                support[family] += 1
        if named:
            choices = {self.membership.get(scope, scope) for scope in named}
        else:
            choices = set(weights)
        ranked = sorted(choices, key=lambda root: (-weights[root], root))
        if not ranked:
            return None
        root = ranked[0]
        if root not in self.families or not named and support[root] < 2:
            return None
        if len(ranked) > 1 and weights[root] <= weights[ranked[1]]:
            return None
        return root, "named" if named else "opened_sources"

    def candidates(self, question, root, visible, *, limit=100):
        """Rank complete originals in verified successor or same-topic scopes."""
        earlier = bool(EARLIER.search(question) and not CHANGE_QUESTION.search(question))
        successor = (root,) if earlier else self.families[root]
        channel, _, topic, _ = root
        topic_scopes = [scope for scope in self.archive.episodes if scope[0] == channel and scope[2] == topic]
        focus = terms(question) - SEARCH_NOISE - QUERY_NOISE
        specific = focus - terms(" ".join(root[:3]))
        weights = self.archive.transcript.term_weights
        visible = set(visible)

        def rank(scopes):
            rows = [message for scope in scopes for message in self.archive.episodes[scope].messages
                    if message.node not in visible and message.words & focus]
            return [row.node for row in sorted(rows, key=lambda message: (
                -sum(weights[word] for word in sorted(message.words & focus)),
                -len(message.words & specific), message.time, message.node))[:limit]]

        return {"linked": rank(successor), "topic": rank(topic_scopes)}
