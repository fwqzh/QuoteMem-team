"""Retrieve short, verifiable spans from original, scoped conversation messages."""

import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass

from examples.groupmem_bridges import DATE_EVIDENCE, DATE_QUESTION, FACET, OWNER_EVIDENCE, OWNER_QUESTION, SEARCH_NOISE
from examples.groupmem_evidence_paths import FIRST_PERSON, JOIN
from examples.groupmem_investigator import compact
from examples.groupmem_updates import Message, update_query
from quotemem_team.search import terms


BOUNDARY = re.compile(r"(?<=[.!?])(?:[”'\"])?\s+|\n{2,}")
LITERAL = re.compile(r'["“]([^"”]{3,100})["”]')
MONTH_DATE = re.compile(r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
                        r"aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.? +\d{1,2}\b", re.I)
MAX_ATOM = 440
STARTS_WITH_REFERENCE = re.compile(r"^(?:it|this|that|they|these|those|as discussed|as agreed)\b", re.I)


@dataclass(frozen=True)
class SourceSpan:
    message: Message
    start: int
    end: int

    @property
    def quote(self):
        return self.message.text[self.start:self.end]

    def render(self):
        source = self.message
        return (f"[{source.channel} / {source.timestamp} / {source.author} ({source.role}) / "
                f"{source.node} / chars {self.start}:{self.end}]\n{self.quote}")


def _interval(text, low, high):
    while low < high and text[low].isspace():
        low += 1
    while high > low and text[high - 1].isspace():
        high -= 1
    return low, high


def spans(message):
    """Form contiguous excerpts, retaining closing punctuation and short continuations."""
    text = message.text
    pieces = [(m.start() + (0 if m.group()[0].isspace() else 1), m.end()) for m in BOUNDARY.finditer(text)]
    left = 0
    intervals = []
    for end, resume in [*pieces, (len(text), len(text))]:
        low, high = _interval(text, left, end)
        left = resume
        while high - low > MAX_ATOM:
            cut = text.rfind(" ", low + 120, low + MAX_ATOM)
            if cut < 0:
                cut = low + MAX_ATOM
            intervals.append((low, cut))
            low, high = _interval(text, cut, high)
        if high <= low:
            continue
        if intervals and high - low < 24 and high - intervals[-1][0] <= MAX_ATOM:
            intervals[-1] = intervals[-1][0], high
        else:
            intervals.append((low, high))
    return [SourceSpan(message, low, high) for low, high in intervals]


def normalized_label(value):
    return " ".join(re.findall(r"\w+", value.casefold().replace("&", " and ")))


def facets(question, alternate_queries=()):
    groups = [terms(question) - SEARCH_NOISE]
    for value in [*FACET.split(question, maxsplit=4), *JOIN.split(question, maxsplit=4)]:
        fields = terms(value) - SEARCH_NOISE
        if 2 <= len(fields) < len(groups[0]) and fields not in groups:
            groups.append(fields)
    for value in alternate_queries[:4]:
        fields = terms(value) - SEARCH_NOISE
        if 2 <= len(fields) <= 15 and fields not in groups:
            groups.append(fields)
    return groups[:10]


class SpanIndex:
    """Index source offsets and short verbatim text within a caller-approved corpus."""

    def __init__(self, transcript, labels=None):
        self.transcript = transcript
        self.segments = [None]
        self.by_message = defaultdict(list)
        labels = {node: normalized_label(label) for node, label in (labels or {}).items()}
        names = sorted(set(labels.values()) - {""})
        self.labels = {name: f"group{index}" for index, name in enumerate(names)}
        self.database = sqlite3.connect(":memory:")
        self.database.execute("CREATE VIRTUAL TABLE atom USING fts5(body, scope, track, tokenize='porter unicode61')")
        inserts = []
        for message in transcript.by_node.values():
            label = self.labels.get(labels.get(message.node), "")
            for span in spans(message):
                number = len(self.segments)
                self.segments.append(span)
                self.by_message[message.node].append(number)
                inserts.append((number, span.quote, f"{message.channel} {message.role}", label))
        self.database.executemany("INSERT INTO atom(rowid,body,scope,track) VALUES (?,?,?,?)", inserts)
        self.database.commit()

    def close(self):
        self.database.close()

    def _hits(self, expression, limit):
        return [row[0] for row in self.database.execute(
            "SELECT rowid FROM atom WHERE atom MATCH ? ORDER BY bm25(atom,1.0,0.18,0.0),rowid LIMIT ?",
            (expression, limit),
        )]

    def declared_tracks(self, question):
        phrase = f" {normalized_label(question)} "
        ordered = sorted(self.labels, key=lambda name: (-len(name), name))
        matched = [name for name in ordered if len(terms(name)) >= 2 and f" {name} " in phrase]
        return [name for index, name in enumerate(matched) if not any(name in earlier for earlier in matched[:index])][:3]

    def retrieve(self, question, asker, *, dense_nodes=(), initial_passages=(), alternate_queries=(), limit=92):
        """Fuse sparse span matches, semantic message hits and source neighborhoods."""
        grouped = facets(question, alternate_queries)
        query = grouped[0]
        if not query:
            return []
        weights = self.transcript.term_weights
        desired = DATE_EVIDENCE if DATE_QUESTION.search(question) else (
            OWNER_EVIDENCE if OWNER_QUESTION.search(question) else None)
        personal = bool(asker and FIRST_PERSON.search(question))
        current = update_query(question)
        scores = Counter()

        def strength(number):
            span = self.segments[number]
            item = span.message
            lexical = sum(weights.get(word, 0) for word in terms(span.quote) & query)
            cue = bool(desired and desired.search(span.quote) or desired is DATE_EVIDENCE and MONTH_DATE.search(span.quote))
            return lexical + (2.2 if cue else 0) + (1.6 if item.author == asker and personal else 0)

        def offer(numbers, *, gain, offset=19):
            for rank, number in enumerate(numbers):
                scores[number] += gain * offset / (offset + rank)

        def sparse(group):
            words = sorted(group, key=lambda word: (-weights.get(word, 0), word))[:15]
            return " OR ".join(f'"{word}"' for word in words)

        for index, group in enumerate(grouped):
            expression = sparse(group)
            if expression:
                offer(self._hits(expression, 95 if index == 0 else 26), gain=1 if index == 0 else 0.45)
        for label in self.declared_tracks(question):
            track = self.labels[label]
            residual = query - terms(label) or query
            offer(self._hits(f'track:{track} AND ({sparse(residual)})', 100), gain=1.10)
            for value in alternate_queries[:4]:
                subset = (terms(value) - SEARCH_NOISE) - terms(label)
                if len(subset) >= 2:
                    offer(self._hits(f'track:{track} AND ({sparse(subset)})', 24), gain=0.35)
        for literal in LITERAL.findall(question)[:4]:
            expression = '"' + " ".join(re.findall(r"\w+", literal.casefold())) + '"'
            if expression != '""':
                offer(self._hits(expression, 55), gain=1.1)
        for rank, node in enumerate(dense_nodes[:100]):
            best = sorted(self.by_message.get(node, ()), key=lambda number: (-strength(number), number))[:2]
            offer(best, gain=0.65 * 22 / (22 + rank))
        known = self.transcript.passage_nodes(initial_passages[:6])
        for node in sorted(known):
            head = self.transcript.by_node[node]
            for peer in self.transcript.neighbors(head):
                if peer.node != head.node and peer.channel == head.channel:
                    best = max(self.by_message[peer.node], key=strength, default=None)
                    if best is not None:
                        scores[best] += 0.24

        def priority(number):
            source = self.segments[number].message
            return scores[number] + min(0.64, strength(number) / (10 + len(query))) + (
                0.25 if current and source.revision and source.committed else 0
            ) - (0.12 if current and source.tentative and not source.committed else 0)

        return [self.segments[n] for n in sorted(scores, key=lambda number: (-priority(number), number))[:limit]]

    def with_adjacent_spans(self, question, ranked):
        """Keep a contiguous neighboring sentence when an anchor needs its reference or fact."""
        date = DATE_QUESTION.search(question)
        owner = OWNER_QUESTION.search(question)
        desired = DATE_EVIDENCE if date else OWNER_EVIDENCE if owner else None

        def has_value(span):
            return (desired is not None and desired.search(span.quote)) or (date and MONTH_DATE.search(span.quote))

        contextual = []
        for span in ranked:
            values = [self.segments[number] for number in self.by_message[span.message.node]]
            pos = values.index(span)
            before = values[max(0, pos - 1):pos]
            after = values[pos + 1:pos + 2]
            match = [candidate for candidate in [*after, *before] if has_value(candidate)] if not has_value(span) else []
            if before and STARTS_WITH_REFERENCE.search(span.quote):
                match.insert(0, before[0])
            if match and max(span.end, match[0].end) - min(span.start, match[0].start) <= MAX_ATOM * 2:
                other = match[0]
                span = SourceSpan(span.message, min(span.start, other.start), max(span.end, other.end))
            contextual.append(span)
        return contextual


def build_context(original, candidates, count, budget, *, anchor_count=3, maximum_spans=42):
    """Fit diverse source passages under an evidence budget, keeping the leading Team hits."""
    protected = original[:anchor_count]
    exact = [" ".join(passage.split()) for passage in protected]
    by_source = Counter()
    used = set()
    chosen = []
    for span in candidates:
        node = span.message.node
        normalized = " ".join(span.quote.split()).casefold()
        if by_source[node] >= 2 or normalized in used or any(normalized in part.casefold() for part in exact):
            continue
        chosen.append(span.render())
        by_source[node] += 1
        used.add(normalized)
        if len(chosen) >= maximum_spans:
            break
    return compact(protected, [*chosen, *original[anchor_count:]], count, budget)
