"""Search original team message clauses by topic and the relationship they express."""

from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
import re
import sqlite3

from examples.groupmem_bridges import DATE_EVIDENCE, DATE_QUESTION, OWNER_EVIDENCE, OWNER_QUESTION
from examples.groupmem_change_briefs import REASON
from examples.groupmem_source_spans import MONTH_DATE, facets, normalized_label, spans
from examples.groupmem_updates import COMMIT, REVISION, TENTATIVE, update_query
from quotemem_team.search import terms


def pattern(value):
    return re.compile(r"\b(?:" + value + r")\b", re.I)


APPROVAL = pattern(r"approv\w*|sign[- ]off|sign(?:s|ed)? off|ratif\w*")
CUSTODY = pattern(r"track(?:ed|ing)?|log(?:ged|ging)?|record(?:ed|ing)?|backlog|board|ledger|register|ticket")
DEFINITION = pattern(r"means?|defined as|refers? to|stands? for|short for|(?:call|label|name)(?:ed|s)? (?:it|this)")
RULE = pattern(r"must|should|only|never|always|allow\w*|reject\w*|require\w*|default|unless|fall(?:s|ing)? back")
LOCATOR = pattern(r"where|which (?:file|doc\w*|board|sheet|track\w*)")
RULE_QUESTION = pattern(r"rule|fallback|how (?:should|must)|which (?:policy|convention)")
REASON_QUESTION = pattern(r"why|what (?:caused|prompted|motivated|reason)")
DEFINITION_QUESTION = pattern(r"(?:what|which).{0,60}(?:mean|stand for|definition)|how.{0,40}defined")
OPEN = pattern(r"tbd|pending|unknown|await\w*|yet to|please (?:name|set|confirm|assign)|not (?:named|assigned|set)")
DUE = pattern(r"deadline|by|due|before|until|no later than|target")
DATE_LITERAL = pattern(r"\d{4}-\d\d-\d\d|\d{1,2}/\d{1,2}(?:/\d{2,4})?")
URL = re.compile(r"https?://", re.I)
MAX_GROUPS = 4


def requested(question):
    """Identify relations in a question without depending on its benchmark category."""
    found = []
    for label, regex in (("deadline", DATE_QUESTION), ("approval", APPROVAL), ("owner", OWNER_QUESTION),
                         ("location", LOCATOR), ("reason", REASON_QUESTION), ("rule", RULE_QUESTION),
                         ("definition", DEFINITION_QUESTION)):
        if regex.search(question):
            found.append(label)
    if update_query(question):
        found.append("revision")
    return tuple(found)


def source_relations(text):
    """Classify retrieval cues in one original clause without deciding its truth."""
    labels = []
    date = DATE_EVIDENCE.search(text) or MONTH_DATE.search(text) or DATE_LITERAL.search(text)
    if DUE.search(text) and (date or OPEN.search(text)):
        labels.append("deadline")
    for label, regex in (("approval", APPROVAL), ("owner", OWNER_EVIDENCE), ("reason", REASON),
                         ("rule", RULE), ("definition", DEFINITION)):
        if regex.search(text):
            labels.append(label)
    if CUSTODY.search(text) or URL.search(text):
        labels.append("location")
    if REVISION.search(text):
        labels.append("revision")
    return tuple(labels)


def fts_words(words):
    return " OR ".join('"' + word.replace('"', '""') + '"' for word in words)


@dataclass(frozen=True)
class Hit:
    excerpts: tuple
    relations: tuple[str, ...]


class RelationIndex:
    """A clause-level side index whose returned evidence always comes from the source."""

    def __init__(self, archive):
        self.archive = archive
        self.transcript = archive.transcript
        self.excerpts = [None]
        self.relations = {}
        self.by_node = defaultdict(list)
        descriptions = {
            node: tuple(filter(None, (normalized_label(value) for value in (channel, phase, topic))))
            for node, (channel, phase, topic, _) in archive.membership.items()
        }
        labels = sorted({name for names in descriptions.values() for name in names if len(terms(name)) >= 2})
        self.names = {name: f"scope{index}" for index, name in enumerate(labels)}
        self.labels = {node: tuple(self.names[name] for name in names if name in self.names)
                       for node, names in descriptions.items()}
        for message in self.transcript.by_node.values():
            for span in spans(message):
                key = len(self.excerpts)
                self.excerpts.append(span)
                self.by_node[message.node].append(key)
                self.relations[key] = source_relations(span.quote)
        self.database = sqlite3.connect(":memory:")
        self.database.execute("CREATE VIRTUAL TABLE clause USING fts5(body, domain, relation, house, "
                              "tokenize='porter unicode61')")
        self.database.executemany("INSERT INTO clause(rowid,body,domain,relation,house) VALUES (?,?,?,?,?)",
                                  self._rows())

    def close(self):
        self.database.close()

    def _rows(self):
        for key, span in enumerate(self.excerpts[1:], 1):
            message = span.message
            yield (key, span.quote, f"{message.role} {message.channel}", " ".join(self.relations[key]),
                   " ".join(self.labels[message.node]))

    def _sparse(self, expression, limit):
        query = "SELECT rowid FROM clause WHERE clause MATCH ? ORDER BY bm25(clause,1.0,0.18,0.0,0.0),rowid LIMIT ?"
        with closing(self.database.execute(query, (expression, limit))) as cursor:
            return [row[0] for row in cursor]

    def retrieve(self, question, known, *, typed, limit=32):
        modes = requested(question)
        if not modes:
            return ()
        text = f" {normalized_label(question)} "
        named = sorted((name for name in self.names if f" {name} " in text), key=lambda name: (-len(name), name))
        names = [name for i, name in enumerate(named) if not any(name in prev for prev in named[:i])][:3]
        scope_terms = set().union(*(terms(name) for name in names))
        grouped = facets(question)
        scores = Counter()
        weights = self.transcript.term_weights

        def add(expression, gain, width):
            for rank, key in enumerate(self._sparse(expression, width)):
                scores[key] += gain / (1 + rank / 18)

        for index, group in enumerate(grouped[:MAX_GROUPS]):
            focus = group - scope_terms or group
            words = sorted(focus, key=lambda word: (-weights.get(word, 0), word))[:12]
            if not words:
                continue
            expression = f"body:({fts_words(words)})"
            if typed:
                expression += f" AND relation:({fts_words(modes)})"
            add(expression, 1 if index == 0 else 0.5, 80 if index == 0 else 30)
            if names:
                scoped = fts_words(self.names[name] for name in names)
                add(f"{expression} AND house:({scoped})", 1.25 if index == 0 else 0.65, 55)

        matched = set(modes)
        unique = set(known)
        selected = []
        count = sum(weights.get(word, 0) for word in grouped[0]) or 1

        def priority(key):
            span = self.excerpts[key]
            overlap = terms(span.quote) & grouped[0] - scope_terms
            phrase_mass = sum(weights.get(word, 0) for word in sorted(overlap)) / count
            affirmed = COMMIT.search(span.quote) and not TENTATIVE.search(span.quote)
            cue = 0.16 * bool(typed and "revision" in matched and affirmed)
            return -(scores[key] + 0.85 * phrase_mass + cue), key

        for key in sorted(scores, key=priority):
            span = self.excerpts[key]
            node = span.message.node
            if node in unique:
                continue
            required = matched.intersection(self.relations[key])
            if typed and not required:
                continue
            excerpts = (span,)
            if typed and OPEN.search(span.quote):
                response = self._reply(span, matched, unique)
                if response is not None:
                    excerpts = (span, response)
            unique.update(excerpt.message.node for excerpt in excerpts)
            selected.append(Hit(excerpts, tuple(sorted(required))))
            if len(selected) == limit:
                break
        return tuple(selected)

    def _reply(self, anchor, required, excluded):
        message = anchor.message
        for reply in self.transcript.children.get(message.node, ()):
            if (reply.node in excluded or reply.channel != message.channel or reply.time <= message.time
                    or self.archive.membership[message.node] != self.archive.membership[reply.node]):
                continue
            for key in self.by_node[reply.node]:
                span = self.excerpts[key]
                if required.intersection(self.relations[key]) and not OPEN.search(span.quote):
                    return span
        return None
