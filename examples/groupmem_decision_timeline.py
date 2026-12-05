"""Link quoted decision changes to earlier sources before a team-memory read."""

from collections import defaultdict
from dataclasses import dataclass
import re

from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_conversation_windows import MESSAGE_ID
from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_evidence_inquiry import reader_context
from examples.groupmem_source_spans import SourceSpan, spans
from examples.groupmem_updates import COMMIT, REVISION, TENTATIVE, update_query
from quotemem_team.search import terms


CHANGE = re.compile(
    r"\b(?:supersed(?:e[sd]?|ing)|replac(?:e[sd]?|ing)|would rather|rather than|"
    r"moved from|switch(?:ed|ing)? from|originally.{1,120}\bnow|"
    r"defer(?:s|red?|ring)?|delay(?:s|ed|ing)?|postpon(?:e[sd]?|ing)|"
    r"reopen(?:ed|ing)?|pull(?:ed|ing)? back|scrap(?:ped|ping)?|drop(?:ped|ping)? "
    r"(?:the|our|that)|stop(?:ped|ping)? using)\b",
    re.I,
)
SPECULATIVE = re.compile(
    r"\b(?:we could|i would|i suggest|if needed|if we|could switch|would change|would rather|"
    r"please consider|recommend(?:ing)?|not yet|still considering)\b",
    re.I,
)
CHANGE_NOISE = {
    "change", "changed", "confirm", "confirmed", "decide", "decision", "follow", "instead",
    "latest", "new", "now", "previous", "replace", "replaced", "shift", "switch", "updated",
}
LINK_LIMIT = 36


@dataclass(frozen=True)
class Event:
    span: SourceSpan
    words: frozenset
    kind: str


@dataclass(frozen=True)
class Transition:
    later: Event
    earlier: Event | None
    link: str


def decision_event(message):
    """Select a verbatim change or decision clause and leave proposals uncommitted."""
    fallback = None
    for span in spans(message):
        quote = span.quote
        words = frozenset(terms(quote)-SEARCH_NOISE-CHANGE_NOISE)
        if not words:
            continue
        uncertain = bool(TENTATIVE.search(quote) or SPECULATIVE.search(quote) or quote.rstrip().endswith("?"))
        transition = bool(REVISION.search(quote) or CHANGE.search(quote))
        if transition:
            # A question or suggestion remains a proposal even if another sentence commits to a different action.
            if not uncertain:
                return Event(span,words,"change")
            fallback = fallback or Event(span,words,"proposal")
        elif not uncertain and len(words) >= 2 and COMMIT.search(quote):
            fallback = Event(span,words,"decision")
    return fallback


def visible_message_ids(passages, available):
    return {
        node
        for passage in passages
        for line in passage.splitlines()
        if line.startswith("[")
        for node in MESSAGE_ID.findall(line)
        if node in available
    }


class DecisionTimeline:
    """Keep candidate state transitions scoped to the original publication context."""

    def __init__(self, transcript):
        self.episodes = EpisodeIndex(transcript,declared=True)
        self.transcript = self.episodes.transcript
        self.events = {}
        self.transitions = []
        self.postings = defaultdict(list)
        self.by_scope = defaultdict(list)
        self.by_source = defaultdict(list)
        self.history = defaultdict(list)
        ordered = sorted(self.transcript.by_node.values(),key=lambda item:(item.time,item.node))
        for message in ordered:
            event = decision_event(message)
            if event is None:
                continue
            key = self.episodes.membership[message.node]
            if event.kind=="change":
                earlier,link = self._older(event,key)
                self._insert(Transition(event,earlier,link),key)
            self.events[message.node] = event
            self.history[key].append(event)

    def _older(self, event, scope):
        current = event.span.message
        ancestor = self.transcript.by_node.get(current.parent)
        for _ in range(3):
            if (ancestor is None or self.episodes.membership[ancestor.node]!=scope
                    or ancestor.time>=current.time):
                break
            older = self.events.get(ancestor.node)
            if older is not None:
                return older,"reply"
            ancestor = self.transcript.by_node.get(ancestor.parent)

        def shared(earlier):
            terms_in_both = earlier.words & event.words
            return sum(self.transcript.term_weights.get(word,0.0) for word in sorted(terms_in_both))

        predecessor = [
            candidate for candidate in self.history[scope][-LINK_LIMIT:]
            if candidate.span.message.time < current.time and len(candidate.words & event.words) >= 2
        ]
        if not predecessor:
            return None,"standalone"
        older = max(predecessor,key=lambda item:(shared(item),item.span.message.time,item.span.message.node))
        return older,"overlap"

    def _insert(self, record, scope):
        index = len(self.transitions)
        self.transitions.append(record)
        self.by_scope[scope].append(index)
        nodes = [record.later.span.message.node]
        vocabulary = set(record.later.words)
        if record.earlier is not None:
            vocabulary.update(record.earlier.words)
            nodes.append(record.earlier.span.message.node)
        for node in nodes:
            self.by_source[node].append(index)
        for word in vocabulary:
            self.postings[word].append(index)

    def retrieve(self, question, passages, *, limit=3):
        query = terms(question)-SEARCH_NOISE-CHANGE_NOISE
        if not query or not update_query(question):
            return []
        index = self.transcript
        visible = visible_message_ids(passages,index.by_node)
        scopes,named = self.episodes.scope(question,passages,index.scores(query))
        found = {i for word in query for i in self.postings.get(word,())}
        for node in visible:
            found.update(self.by_source.get(node,()))
        if named:
            allowed = {i for scope in scopes for i in self.by_scope[scope]}
            found.intersection_update(allowed)
        if not found:
            return []
        focus = query-set().union(*(terms(self.episodes.phase_labels.get(scope,"")) for scope in scopes)) if named else query
        focus = focus or query
        def overlap(words):
            common = focus & words
            return len(common), sum(index.term_weights.get(word,0.0) for word in sorted(common))

        def priority(number):
            record = self.transitions[number]
            message = record.later.span.message
            closer = self.episodes.membership[message.node] in scopes
            tail_size,tail_score = overlap(record.later.words)
            head_size,head_score = overlap(record.earlier.words) if record.earlier is not None else (0,0)
            anchored = record.earlier is not None and record.earlier.span.message.node in visible
            total = max(tail_score,head_score) + 0.25*min(tail_score,head_score) + 1.4*closer + 2.2*anchored
            if record.link=="reply":
                total += 0.7
            return (not anchored and max(tail_size,head_size)<min(2,len(focus)), -total, -message.time.timestamp(), message.node)

        ranked = sorted(found,key=priority)
        chosen = []
        for number in ranked:
            record = self.transitions[number]
            if priority(number)[0] or record.later.span.message.node in visible:
                continue
            if len(chosen)>=limit:
                break
            chosen.append(record)
        return chosen


def augment(timeline, question, initial, count, cap):
    """Put the source-backed change and its earlier context next to the established evidence."""
    transitions = timeline.retrieve(question,initial)
    visible = visible_message_ids(initial,timeline.transcript.by_node)
    additions = []
    refs = []
    for item in transitions:
        source_parts = []
        earlier = item.earlier
        if earlier is not None and earlier.span.message.node not in visible:
            source_parts.append(earlier.span.render())
            visible.add(earlier.span.message.node)
        source_parts.append(item.later.span.render())
        visible.add(item.later.span.message.node)
        additions.append("\n\n".join(source_parts))
        refs.append({"later":item.later.span.message.node,
                     "earlier":earlier.span.message.node if earlier is not None else None,
                     "link":item.link})
    if not additions:
        return initial,[]
    evidence = reader_context(initial,additions,count,cap)
    included = [entry for entry,text in zip(refs,additions,strict=True) if text in evidence]
    return evidence, included
