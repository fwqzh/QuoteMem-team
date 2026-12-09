"""Index exact ownership statements and explicit requests to name an owner."""

from collections import defaultdict
from dataclasses import dataclass
import re

from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_source_spans import SourceSpan, normalized_label, spans
from quotemem_team.search import terms


ROLE = r"(?:owner|approver|point of contact|delegate|backup owner|lead)"
SPLIT = re.compile(r"[,;\n]+|\s+(?:but|whereas)\s+", re.I)
SUBJECT_STOP = re.compile(r"\s+(?:today|tomorrow|now|asap|by|before|after|so that|because)\b", re.I)
PERSON = r"(?:[@#]?\w[\w'’./-]*)(?:[ \t]+[@#]?\w[\w'’./-]*){0,4}"
OPEN_BEFORE = re.compile(rf"\b(?:name|assign|designate|identify)(?:s|ing)?\s+(?P<field>.{{1,100}}?\b{ROLE}\b(?:\s+for\s+[^.!?]{{2,65}})?)", re.I)
OPEN_AFTER = re.compile(rf"(?P<field>[\w][\w \t@'’/-]{{0,80}}\b{ROLE})\s+(?:is\s+)?(?:still\s+)?(?:pending|unassigned|unknown|unclear|not\s+(?:yet\s+)?(?:named|assigned|confirmed)|to\s+be\s+(?:named|assigned))\b", re.I)
DIRECT = re.compile(rf"^(?P<field>[^.!?]{{2,90}}?\b{ROLE})\s+(?:is\s+|:\s*)(?P<holder>{PERSON})$", re.I)
OWNS = re.compile(rf"^(?P<holder>{PERSON})\s+(?:owns|is responsible for)\s+(?P<field>[^.!?]{{2,145}})$", re.I)
CANNOT_CONFIRM = re.compile(
    r"\?|\b(?:if|unless|would|could|should|may|might|maybe|perhaps|propos\w*|suggest\w*|"
    r"recommend\w*|candidate|please|must|need(?:s|ed)?|pending|unknown|unassigned|unclear|not|"
    r"never|to be|will be|cannot|can you|do we|no owner|still deciding|for example)\b", re.I,
)
NOT_HOLDER = frozenset({"i", "you", "we", "he", "she", "they", "it", "someone", "anyone", "tbd", "none",
                        "open", "set", "needed", "missing", "blocking", "unresolved", "separate", "required"})
ASSIGNMENT_QUESTION = re.compile(r"\b(?:who|whom|owner|owns|responsible|assigned|assignee|approver|delegate)\b", re.I)


@dataclass(frozen=True)
class Assignment:
    span: SourceSpan
    field: str
    holder: str = ""

    @property
    def key(self):
        return normalized_label(self.field)

    def render(self):
        if self.holder:
            return f"Ownership statement in this clause | field: {self.field} | named holder: {self.holder}"
        return f"Request to fill an ownership field | field: {self.field} | this clause supplies no holder"


def clauses(message):
    for span in spans(message):
        offset = 0
        pieces = SPLIT.finditer(span.quote)
        for low, high in [*((part.start(), part.end()) for part in pieces), (len(span.quote), len(span.quote))]:
            raw = span.quote[offset:low]
            left = offset + len(raw) - len(raw.lstrip(" \t—–-"))
            right = offset + len(raw.rstrip())
            if left < right:
                yield SourceSpan(message, span.start + left, span.start + right)
            offset = high


def field_text(text):
    text = SUBJECT_STOP.split(text.strip(" .!?-—"), maxsplit=1)[0]
    return re.sub(r"^(?:the|a|an)\s+", "", text, flags=re.I).strip()


def assignments(message):
    """Use clause-local cues and preserve the exact scope of each observation."""
    for span in clauses(message):
        quote = span.quote
        for pattern in (OPEN_BEFORE, OPEN_AFTER):
            if match := pattern.search(quote):
                field = field_text(match["field"])
                if terms(field) - SEARCH_NOISE:
                    yield Assignment(span, field)
                break
        else:
            if CANNOT_CONFIRM.search(quote):
                continue
            match = DIRECT.fullmatch(quote.rstrip(".!")) or OWNS.fullmatch(quote.rstrip(".!"))
            if not match:
                continue
            holder = match["holder"].strip()
            field = field_text(match["field"])
            if (not terms(field) - SEARCH_NOISE or not terms(holder) or
                    terms(holder) & NOT_HOLDER or ":" in field):
                continue
            yield Assignment(span, field, holder)


class AssignmentEvidence:
    """Search observations built from original text in a caller's allowed archive."""

    def __init__(self, archive):
        self.archive = archive
        self.transcript = archive.transcript
        self.records = []
        self.by_message = defaultdict(list)
        self.postings = defaultdict(list)
        self.words = []
        for message in self.transcript.by_node.values():
            for observation in assignments(message):
                number = len(self.records)
                self.records.append(observation)
                words = terms(observation.field) - SEARCH_NOISE
                self.words.append(words)
                self.by_message[message.node].append(number)
                for word in words:
                    self.postings[word].append(number)

    def response(self, pending):
        """Connect only a direct later answer to the same explicitly named field."""
        if pending.holder:
            return ()
        node = pending.span.message
        scope = self.archive.membership[node.node]
        confirmations = [self.records[number] for message in self.transcript.children[node.node]
                         if message.time > node.time and self.archive.membership[message.node] == scope
                         for number in self.by_message[message.node]]
        return tuple(item for item in confirmations if item.holder and item.key == pending.key)

    def search(self, question, context, *, limit=4):
        if not ASSIGNMENT_QUESTION.search(question) or limit <= 0:
            return ()
        index = self.transcript
        query = terms(question) - SEARCH_NOISE
        scopes, named = self.archive.scope(question, context, index.scores(query))
        focus = query - set().union(*(terms(self.archive.phase_labels.get(scope, "")) for scope in scopes)) if named else query
        focus = focus or query
        found = {number for word in focus for number in self.postings.get(word, ())}
        pool = []
        for number in found:
            item = self.records[number]
            scope = self.archive.membership[item.span.message.node]
            common = focus & self.words[number]
            if len(common) < min(2, len(focus)) or (named and scope not in scopes):
                continue
            score = sum(index.term_weights.get(word, 0) for word in sorted(common))
            pool.append((-(score + 1.3 * (scope in scopes)), number))
        ordered = [number for _, number in sorted(pool)]
        # Give questions with similar assignments a chance to see both observed states.
        if limit >= 2:
            confirmed = next((n for n in ordered if self.records[n].holder), None)
            pending = next((n for n in ordered if not self.records[n].holder), None)
            if confirmed is not None and pending is not None:
                ordered = list(dict.fromkeys([confirmed, pending, *ordered]))
        return tuple(self.records[n] for n in ordered[:limit])
