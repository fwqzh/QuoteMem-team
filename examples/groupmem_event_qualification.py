"""Qualify new event evidence against the requested subject and the current read."""

from dataclasses import dataclass
import re

from examples.groupmem_bridges import DATE_QUESTION, OWNER_QUESTION, SEARCH_NOISE
from examples.groupmem_episode_index import GENERIC_LABEL
from examples.groupmem_event_index import cues
from examples.groupmem_evidence_paths import artifact_links
from examples.groupmem_phase_revisions import PhaseRevisions
from examples.groupmem_source_spans import BOUNDARY, normalized_label
from examples.groupmem_updates import update_query
from quotemem_team.search import terms


ARTIFACT_QUESTION = re.compile(r"\b(?:url|link|web address)\b", re.I)
GENERIC_OBJECT = {"issue", "issues", "strategy", "policy", "method", "general", "artifact", "document",
                  "url", "link", "work", "do", "did", "done"}


@dataclass(frozen=True)
class EventQuestion:
    focus: dict
    scope: frozenset
    titles: tuple
    requested: str

    def body_score(self, text):
        """Check whether one local clause group supplies both the subject and answer type."""
        pieces = BOUNDARY.split(text)
        windows = [*pieces, *(f"{left} {right}" for left, right in zip(pieces, pieces[1:]))]
        # With no specific residual subject, the declared scope supplies the subject.
        minimum = min(1 if self.scope else 2, len(self.focus))
        best = 0.0
        for window in windows:
            words = terms(window)
            matched = self.focus.keys() & words
            if len(matched) < minimum:
                continue
            labels = cues(window)
            answer_type = (
                self.requested in labels
                or self.requested == "artifact" and bool(artifact_links(window))
                or self.requested == "decision" and any(label in labels for label in
                                                         ("reported change", "stated decision", "tentative discussion"))
                or self.requested == "specific"
            )
            if answer_type:
                best = max(best, 0.20 + sum(self.focus[word] for word in sorted(matched)))
        return best


class EventQualification:
    """Allow independently grounded links even outside an already retrieved phase."""

    def __init__(self, archive):
        self.archive = archive
        self.messages = archive.transcript.by_node
        self.weights = archive.transcript.term_weights
        self.families = PhaseRevisions(archive).membership

    def question(self, text):
        name = f" {normalized_label(text)} "
        phase = [(scope, label) for scope, label in self.archive.phase_labels.items()
                 if len(terms(label) - GENERIC_LABEL) >= 2 and f" {label} " in name]
        matches = phase or [(scope, label) for scope, label in self.archive.topic_labels.items()
                            if len(terms(label) - GENERIC_LABEL) >= 2 and f" {label} " in name]
        titles = tuple(sorted({label for _, label in matches}))
        family = frozenset(self.families.get(scope, scope) for scope, _ in matches)
        title_terms = terms(" ".join(titles))
        specific = (terms(text) & self.weights.keys()) - SEARCH_NOISE - title_terms - GENERIC_OBJECT
        mass = sum(self.weights[word] for word in sorted(specific))
        focus = {word: self.weights[word] / mass for word in specific}
        requested = "specific"
        for pattern, kind in ((ARTIFACT_QUESTION, "artifact"), (DATE_QUESTION, "schedule"), (OWNER_QUESTION, "ownership")):
            if pattern.search(text):
                requested = kind
                break
        else:
            if update_query(text):
                requested = "decision"
        return EventQuestion(focus, family, titles, requested)

    def strength(self, profile, node, body):
        scope = self.archive.membership[node]
        family = self.families.get(scope, scope)
        if profile.scope and family not in profile.scope:
            literal = f" {normalized_label(body)} "
            if not any(f" {title} " in literal for title in profile.titles):
                return 0.0
        if not profile.focus and not profile.scope:
            return 0.0
        return profile.body_score(body)

    def rank(self, question, baseline, candidates):
        profile = self.question(question)
        existing = max((self.strength(profile, part["node"], part["body"]) for part in baseline), default=0.0)
        evidence = {node: self.strength(profile, node, self.messages[node].text) for node in candidates}
        admitted = [node for node in candidates if evidence[node] >= (0.50 if profile.focus else 0.20)]
        # An equivalent hit adds little when the existing reader already has
        # an excerpt with the same requested type and at least as much subject.
        competitive = [node for node in admitted if evidence[node] > existing + 1e-9]
        return {"bound_event": admitted, "missing_event": competitive}, existing


REQUEST_LINK = re.compile(r"\b(?:what (?:is|was)|which|provide|return)\s+(?:the\s+)?"
                          r"(?:[\w-]+\s+){0,2}(?:url|link|web address)\b", re.I)
REFERENTIAL = re.compile(r"\b(?:same|above|prior|that|this) (?:rule|choice|decision|plan|proposal|approach|threshold|criteria)\b",
                         re.I)
STRUCTURAL_WORDS = {"phase", "project", "during", "stage", "should", "must", "use", "only", "addressing",
                    "rule", "rules", "specification", "spec", "repository"}


class LinkedEventQualification(EventQualification):
    """Check exact named scope and borrow subject wording only from a verified reply."""

    def question(self, text):
        prior = super().question(text)
        words = {word: count for word, count in prior.focus.items()
                 if len(word) >= 2 and word not in STRUCTURAL_WORDS}
        total = sum(words.values())
        focus = {word: value / total for word, value in words.items()}
        requested = "artifact" if REQUEST_LINK.search(text) else (
            "specific" if prior.requested == "artifact" else prior.requested
        )
        if DATE_QUESTION.search(text):
            requested = "schedule"
        return EventQuestion(focus, prior.scope, prior.titles, requested)

    def link_matches(self, profile, text, projects):
        for _, path, _ in artifact_links(text):
            name = f" {normalized_label(path.replace('_', ' '))} "
            if all(f" {label} " in name for label in (*profile.titles, *projects)):
                return True
        return False

    def rank(self, question, baseline, candidates):
        profile = self.question(question)
        name = f" {normalized_label(question)} "
        projects = tuple(sorted({label for label in self.archive.channel_labels.values()
                                 if len(terms(label) - GENERIC_LABEL) >= 2 and f" {label} " in name}))
        focus = set(profile.focus)
        tokens = [word for word in normalized_label(question).split() if word in focus]
        pairs = set(zip(tokens, tokens[1:]))
        seen = {entry["node"] for entry in baseline}
        if profile.requested == "artifact":
            if not (profile.titles or projects) or any(self.link_matches(profile, entry["body"], projects)
                                                       for entry in baseline):
                return []
            return [node for node in candidates if self.link_matches(profile, self.messages[node].text, projects)][:1]

        admissions = []
        for number, node in enumerate(candidates):
            message = self.messages[node]
            strength = self.strength(profile, node, message.text)
            if profile.scope:
                parent = self.messages.get(message.parent)
                if (parent and parent.channel == message.channel and parent.time < message.time
                        and self.archive.membership[parent.node] == self.archive.membership[node]
                        and REFERENTIAL.search(message.text)):
                    joined = parent.text + "\n\n" + message.text
                    inherited = self.strength(profile, node, joined)
                    if inherited > strength and (profile.requested == "specific" or cues(message.text)):
                        strength = inherited
                        if strength >= 0.50:
                            admissions.append((strength, number, node, parent.node))
                        continue
                if strength >= (0.50 if focus else 0.20):
                    admissions.append((strength, number, node, None))
            elif strength >= 0.65:
                content = [word for word in normalized_label(message.text).split() if word in focus]
                count = len(set(content))
                if len(focus) >= 2 and (pairs.intersection(zip(content, content[1:])) or count >= 3):
                    admissions.append((strength, number, node, None))
        linked = [ref for _, _, node, parent in sorted(admissions, key=lambda item: (-item[0], item[1]))[:3]
                  for ref in (node, parent) if ref and ref not in seen]
        return list(dict.fromkeys(linked))
