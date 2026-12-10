"""Build an index of exact source excerpts with separate archival search keys."""

from dataclasses import dataclass
import re

from examples.groupmem_bridges import DATE_EVIDENCE, OWNER_EVIDENCE, SEARCH_NOISE
from examples.groupmem_decision_contrast import revision_cue
from examples.groupmem_decision_timeline import SPECULATIVE
from examples.groupmem_source_spans import MONTH_DATE, STARTS_WITH_REFERENCE, SourceSpan, spans
from examples.groupmem_state_writer import CONDITIONAL, NEGATED_COMMIT, OPEN_DECISION, established
from examples.groupmem_updates import TENTATIVE
from quotemem_team.search import terms


SCHEDULE = re.compile(r"\b(?:due|deadline|scheduled|tentatively|targeting|by end of)\b", re.I)
REFERENCE = re.compile(r"^(?:yes|agreed|confirmed|sounds good|that works|let.s do (?:it|that))\b", re.I)


@dataclass(frozen=True)
class EventKey:
    span: SourceSpan
    cues: tuple
    parent: SourceSpan | None

    def quote_key(self):
        message = self.span.message
        return f"{message.channel}. {message.role}. {self.span.quote}"

    def contextual_key(self, archive):
        message = self.span.message
        episode = archive.episodes[archive.membership[message.node]]
        fields = [message.channel, message.role, self.span.quote, " ".join(self.cues)]
        for label in dict.fromkeys((episode.phase, episode.topic)):
            if label:
                fields.append(label[:140])
        if self.parent is not None:
            fields.append(self.parent.quote[:160])
        return ". ".join(fields)


def cues(quote):
    inferred = []
    changed = revision_cue(quote)
    explicit = established(quote)
    uncertain = any(pattern.search(quote) for pattern in
                    (TENTATIVE, SPECULATIVE, CONDITIONAL, OPEN_DECISION, NEGATED_COMMIT)) or quote.endswith("?")
    if changed or explicit:
        inferred.append("tentative discussion" if uncertain else "reported change" if changed else "stated decision")
    if DATE_EVIDENCE.search(quote) or MONTH_DATE.search(quote) or SCHEDULE.search(quote):
        inferred.append("schedule")
    if OWNER_EVIDENCE.search(quote):
        inferred.append("ownership")
    return tuple(inferred)


def decision_keys(archive):
    """Yield query-independent keys with source offsets kept alongside the index."""
    messages = archive.transcript.by_node
    for node in sorted(messages):
        message = messages[node]
        for excerpt in spans(message):
            quote = excerpt.quote
            labels = cues(quote)
            if not labels or len(terms(quote) - SEARCH_NOISE) < 2:
                continue
            previous = None
            if STARTS_WITH_REFERENCE.search(quote) or REFERENCE.search(quote):
                parent = messages.get(message.parent)
                if parent is not None and parent.channel == message.channel and parent.time < message.time:
                    previous = next(iter(spans(parent)), None)
            yield EventKey(excerpt, labels, previous)
