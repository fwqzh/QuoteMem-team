"""Retrieve source-backed changes of plan, including proposals prompted by new evidence."""

from collections import defaultdict
from dataclasses import dataclass
import re

from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_decision_timeline import CHANGE
from examples.groupmem_updates import QUERY_NOISE, REVISION, update_query
from quotemem_team.search import terms


# A causal explanation and a changed course of action serve different purposes.
# A report containing just one is insufficient for this index.
REASON = re.compile(
    r"\b(?:given|because|based on|turns out|in light of|now that|due to|after (?:reviewing|checking|the|our))\b|"
    r"\b(?:found|show(?:s|ed)?|revealed|flagged|uncovered|learned|noticed|discovered|fails?|failed|misses)\b", re.I,
)
RECONSIDER = re.compile(
    r"\b(?:revisit|rethink|revis(?:e|ing)|rework|adjust|amend|tighten|broaden|expand|narrow|pivot|"
    r"change (?:the|our|my)|earlier (?:plan|call|decision)|original (?:plan|call|decision)|"
    r"previous(?:ly)?|used to|was going to|no longer|on second thought)\b", re.I,
)
ACTION = re.compile(
    r"\b(?:should|need to|let[’']s|i(?:[’']d| would) (?:suggest|recommend)|we(?:[’']ll| will)|"
    r"recommend|propos(?:e|ing)|going forward|instead|now (?:require|include|appl|use)\w*)\b", re.I,
)
LINK = re.compile(r"https?://\S+")


@dataclass(frozen=True)
class ChangeBrief:
    node: str
    strength: int


class ChangeBriefIndex:
    """Find original change rationales independently of the questions and evaluation labels."""

    def __init__(self, archive):
        self.archive = archive
        self.index = archive.transcript
        self.entries = {}
        self.postings = defaultdict(list)
        for message in self.index.by_node.values():
            body = LINK.sub("", message.text)
            reason = REASON.search(body)
            revision = RECONSIDER.search(body)
            changed = CHANGE.search(body) or REVISION.search(body)
            action = ACTION.search(body)
            if not (reason and (revision or changed) and (action or changed)):
                continue
            strength = 1 + bool(revision) + bool(action)
            entry = ChangeBrief(message.node, strength)
            self.entries[message.node] = entry
            for word in message.words:
                self.postings[word].append(message.node)
        self.labels = {key: terms(" ".join(key[:3])) for key in archive.episodes}

    def retrieve(self, question, initial, dense, *, limit=3):
        if not update_query(question) or limit <= 0:
            return []
        q = terms(question) - SEARCH_NOISE - QUERY_NOISE
        if not q:
            return []
        index = self.index
        sparse = index.scores(q)
        scopes, named = self.archive.scope(question, initial, sparse)
        ranks = {node: 1 / (1 + pos / 32) for pos, node in enumerate(dense)}
        candidates = {node for w in q for node in self.postings.get(w, ())}
        scores = []
        for node in candidates:
            m = index.by_node[node]
            scope = self.archive.membership[node]
            if named and scope not in scopes:
                continue
            subject = q - self.labels[scope] or q
            overlap = m.words & subject
            if not overlap or (len(overlap) < 2 and ranks.get(node, 0) < 0.25):
                continue
            mass = sum(index.term_weights.get(w, 0) for w in sorted(subject)) or 1
            coverage = sum(index.term_weights[w] for w in sorted(overlap)) / mass
            score = (coverage * 2 + ranks.get(node, 0) + 0.25 * (scope in scopes)
                     + 0.22 * self.entries[node].strength)
            scores.append((-score, node))
        return [node for _, node in sorted(scores)[:limit]]

    def render(self, nodes):
        """Only the source states whether a change was proposed, adopted, or conditional."""
        packets = []
        for node in nodes:
            message = self.index.by_node[node]
            episode = self.archive.episodes[self.archive.membership[node]]
            packets.append(f"Discussion: {episode.phase} | {episode.topic}\n{message.render()}")
        return packets


COURSE_OF_ACTION = re.compile(
    r"\b(?:approach|plan|policy|method|strategy|procedure|decision|process|workflow|rule|"
    r"changed|updates? (?:were|have)|handl(?:e|ing)|manag(?:e|ing)|decided|agreed)\b", re.I,
)
FACT_LOOKUP = re.compile(
    r"^\s*(?:when\b|who\b|by (?:what|when)\b|on (?:what|which) date\b|"
    r"(?:what|which) (?:is (?:the )?)?(?:exact |specific )?(?:date|time|deadline|name|number|threshold)\b|"
    r"how (?:many|much|long)\b|should i\b)", re.I,
)
INSUFFICIENT = re.compile(
    r"^(?:(?:the |these )?(?:retrieved |available |provided )?(?:passages?|sources?|evidence|context|"
    r"messages?|information) (?:do(?:es)? not|don[’']t|doesn[’']t|cannot|can[’']t|is insufficient)|"
    r"not (?:supported|specified|stated|provided|enough)|(?:there is |there[’']s )?(?:insufficient|"
    r"not enough|no (?:direct |specific |explicit )?(?:information|evidence))|"
    r"(?:i |we )(?:cannot|can[’']t) (?:determine|confirm|answer))\b", re.I,
)


def asks_for_changed_plan(question):
    return update_query(question) and bool(COURSE_OF_ACTION.search(question)) and not FACT_LOOKUP.search(question)


def needs_full_context(brief_answer):
    """Escalate an explicitly unsupported short read to the ordinary memory reader."""
    content = brief_answer.strip().lstrip("*# ").strip()
    return not content or bool(INSUFFICIENT.search(content))
