"""Learn which original clauses address a request from archive reply links."""

from datetime import timedelta
from functools import lru_cache
import re

import numpy as np

from examples.groupmem_bridges import DATE_QUESTION, OWNER_QUESTION, SEARCH_NOISE
from examples.groupmem_event_index import cues
from examples.groupmem_evidence_paths import artifact_links
from examples.groupmem_source_spans import BOUNDARY, normalized_label, spans
from examples.groupmem_updates import update_query
from quotemem_team.search import terms


PERSONAL = re.compile(r"\b(?:i|me|my|mine)\b", re.I)
LINK = re.compile(r"\b(?:url|web address|link to)\b", re.I)
MENTION = re.compile(r"@([\w-]+)")
NOISE = SEARCH_NOISE | {"project", "phase", "did", "need", "would", "could", "s"}
FEATURES = (
    "body_overlap", "clause_overlap", "nonadjacent_cue", "clause_bound_cue",
    "clause_pair", "distinctive_anchors", "clause_focus", "explicit_actor",
    "mentioned_actor", "requested_author", "scope_phrase", "scope_vocab",
    "revision",
)


def focus_words(text):
    return {word for word in terms(text) - NOISE if len(word) >= 2 and any(c.isalpha() for c in word)}


def key_pairs(text, focus):
    filtered = [word for word in normalized_label(text).split() if word in focus]
    return set(zip(filtered, filtered[1:]))


def intent(question):
    if DATE_QUESTION.search(question):
        return "schedule"
    if OWNER_QUESTION.search(question):
        return "ownership"
    if LINK.search(question):
        return "artifact"
    if update_query(question):
        return "decision"
    return ""


def source_intents(quote):
    labels = set(cues(quote))
    if labels & {"reported change", "stated decision", "tentative discussion"}:
        labels.add("decision")
    if artifact_links(quote):
        labels.add("artifact")
    return labels


def final_question(text):
    """Return the last substantive question visible in this original."""
    last = None
    for sentence in BOUNDARY.split(text):
        if sentence.rstrip().endswith("?") and 24 <= len(sentence) <= 300 and len(focus_words(sentence)) >= 3:
            last = sentence.strip()
    return last


class RelationRanker:
    """Score a textual subject and its requested value type in the same source clause."""

    def __init__(self, archive):
        self.archive = archive
        self.index = archive.transcript
        self.material = lru_cache(maxsize=8192)(self._material)

    def _material(self, node):
        msg = self.index.by_node[node]
        scope = self.archive.membership[node]
        episode = self.archive.episodes[scope]
        labels = tuple(normalized_label(label) for label in (episode.phase, episode.topic, episode.channel) if label)
        scope_words = focus_words(" ".join(labels))
        clauses = tuple((span.quote, focus_words(span.quote), source_intents(span.quote)) for span in spans(msg))
        return labels, scope_words, clauses, {item.casefold() for item in MENTION.findall(msg.text)}

    def profile(self, question, asker):
        focus = focus_words(question) & self.index.term_weights.keys()
        mass = sum(self.index.term_weights[word] for word in sorted(focus))
        weights = {word: self.index.term_weights[word] / mass for word in focus}
        strongest = sorted(focus, key=lambda word: (-weights[word], word))[:3]
        return (weights, key_pairs(question, focus), set(strongest), intent(question), asker,
                bool(PERSONAL.search(question)), f" {normalized_label(question)} ",
                {item.casefold() for item in MENTION.findall(question)})

    def features(self, profile, node):
        weights, pairs, strongest, requested, asker, personal, question, mentions = profile
        focus = weights.keys()
        message = self.index.by_node[node]
        labels, scope_words, clauses, actor_mentions = self.material(node)

        def mass(words):
            return sum(weights[word] for word in sorted(words & focus))

        most = max((mass(words) for _, words, _ in clauses), default=0)
        local = max((mass(words) for _, words, kinds in clauses if requested and requested in kinds), default=0)
        shared_pairs = max((len(pairs & key_pairs(quote, focus)) for quote, _, _ in clauses), default=0)
        focused = max((mass(words) * min(1.0, 4 * len(words & focus) / max(1, len(words)))
                       for _, words, _ in clauses), default=0)
        return np.asarray((
            mass(message.words),
            most,
            float(any(requested in kinds for _, _, kinds in clauses)),
            local,
            shared_pairs / max(1, len(pairs)),
            len(message.words & strongest) / max(1, len(strongest)),
            focused,
            float(bool(mentions and message.author.casefold() in mentions)),
            len(mentions & actor_mentions) / max(1, len(mentions)),
            float(bool(personal and message.author == asker)),
            float(any(len(label.split()) >= 2 and f" {label} " in question for label in labels)),
            mass(scope_words),
            float(requested == "decision" and message.revision and message.committed),
        ), dtype=np.float64)


def harvest(archive, limit=2600):
    """Find direct answers and nearby, lexically similar replies to other requests."""
    relation = RelationRanker(archive)
    index = archive.transcript
    replies = index.children
    offsets = {msg.node: i for episode in archive.episodes.values() for i, msg in enumerate(episode.messages)}
    questions = {node: question for node in replies if (source := index.by_node.get(node))
                 and (question := final_question(source.text))}
    intents = {node: intent(question) for node, question in questions.items()}
    samples = []
    for parent, children in sorted(replies.items()):
        if not (question := questions.get(parent)):
            continue
        head = index.by_node[parent]
        profile = relation.profile(question, head.author)
        if not profile[0]:
            continue
        scope = archive.membership[parent]
        episode = archive.episodes[scope].messages
        direct = {msg.node for msg in children}
        for positive in children:
            if (archive.membership[positive.node] != scope or positive.time <= head.time
                    or positive.author == head.author or positive.text.endswith("?")):
                continue
            p = relation.features(profile, positive.node)
            if p[0] <= 0:
                continue
            at = offsets[positive.node]
            nearby = [item for item in episode[max(0, at-42):at+43]
                      if item.parent in questions and item.parent != parent and item.node not in direct
                      and item.time > head.time and abs(item.time - positive.time) <= timedelta(days=3)
                      and archive.membership[item.parent] == scope and index.by_node[item.parent].time < item.time
                      and item.author != head.author and not item.text.endswith("?")
                      and item.text != positive.text and bool(item.words & profile[0].keys())]
            negatives = sorted(nearby, key=lambda item: (
                intents[item.parent] != intents[parent],
                item.role != positive.role,
                -len(item.words & profile[0].keys()),
                abs(item.time - positive.time),
                item.node,
            ))[:3]
            if negatives:
                samples.append((parent, positive.node, [item.node for item in negatives],
                                p, np.asarray([relation.features(profile, item.node) for item in negatives])))
                break
    if len(samples) > limit:
        indices = np.linspace(0, len(samples)-1, limit, dtype=int)
        samples = [samples[i] for i in indices]
    return samples


def fit(differences):
    """Fit a regularized pairwise logistic scorer on observed source preferences."""
    standard = np.maximum(differences.std(axis=0), 0.10)
    scaled = differences / standard
    fitted = np.zeros(scaled.shape[1])
    for _ in range(160):
        logits = np.clip(scaled @ fitted, -30, 30)
        derivative = 1 / (1 + np.exp(logits))
        fitted += 0.22 * (np.mean(derivative[:, None] * scaled, axis=0) - 0.04 * fitted)
    return fitted / standard


FIXED = np.asarray((0.55, 0.35, 0.03, 0.25, 0.17, 0.10, 0.10, 0.15, 0.05, 0.08, 0.20, 0.06, 0.05))
