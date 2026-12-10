"""Rank a calendar value with its original workplace event clause."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import re
import sys

from examples.groupmem import CORPORA
from examples.groupmem_bridges import DATE_QUESTION, SEARCH_NOISE
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_episode_index import normalized
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_phase_revisions import PhaseRevisions
from examples.groupmem_reader_coverage_trial import minilm
from examples.groupmem_source_spans import SourceSpan, spans
from examples.groupmem_updates import TENTATIVE
from examples.temporal import duration_intent
from quotemem_team.search import terms


DATE_CODE = 'groupmem-bound-deadlines-20261206/prototype/examples/groupmem_bound_deadlines.py'
OLD = 'groupmem-bound-deadlines-20261206/ranked.jsonl'
MISSES = 'groupmem-missing-relation-20261210/never-correct-audit.json'
RESERVED = 'groupmem-candidate-choice-20261206/fresh/frozen-cohort.json'
QUESTION_FORMAT = re.compile(r'\s*[\[(]?\b(?:yyyy-mm-dd(?:[ t]hh:mm)?|hh:mm)\b[\])]?', re.I)
CLOCK_REQUIRED = re.compile(r'\b(?:hh:mm|what (?:time|hour)|at what time)\b', re.I)
CLAUSE_SPLIT = re.compile(r';[ \t]*|\n+|,\s+(?=(?:(?:and|then|but|while)\s+)?@|(?:but|then|while|whereas)\b)', re.I)
CLOCK = re.compile(r'\b(?P<hour>\d{1,2})(?::(?P<minute>[0-5]\d)(?::[0-5]\d)?(?![\d:]))?\s*(?P<suffix>[ap]m)?\b', re.I)
CONNECTIVE = re.compile(r'^\s*(?:[,–—-]\s*)?(?:at\s+)?$|^T$', re.I)
RELATION = re.compile(r'\b(no later than|not before|before|after|by|due(?:\s+on)?|on|since)'
                      r'\s+(?:(?:eod|cob|the end of day)\s+(?:on\s+)?)?$', re.I)
OBSERVED = re.compile(r'\b(?:announced|reported|flagged|raised|recorded|observed|confirmed|noted|found|occurred|happened)\b', re.I)
EXPIRY = re.compile(r'\b(?:deadline|by what|by which|due|cut[ -]?off|no later)\b', re.I)
REPORT = re.compile(r'\b(?:when|what date|on what day)\b.{0,100}\b(?:reported|announced|flagged|raised|observed|occurred)\b', re.I)
MODIFIER = re.compile(r'\b(last|next|this)\s+$', re.I)
ISO_JOIN = re.compile(r'(?<=\d)T(?=\d{2}:\d{2})')
NOISE = SEARCH_NOISE | {'date', 'day', 'deadline', 'yyyy', 'hh', 'time', 'calendar', 'by'}
LIMIT = 44


@dataclass(frozen=True)
class EventTime:
    clause: SourceSpan
    expression: SourceSpan
    value: str
    clock: str | None
    relation: str
    tentative: bool

    def value_key(self):
        return self.value + (f' {self.clock}' if self.clock else '')

    def masked(self):
        text = self.clause.message.text
        return text[self.clause.start:self.expression.start] + ' <calendar value> ' + text[self.expression.end:self.clause.end]

    def record(self):
        return {'source': self.clause.message.node, 'clause': [self.clause.start, self.clause.end],
                'expression': [self.expression.start, self.expression.end], 'value': self.value,
                'clock': self.clock, 'relation': self.relation, 'tentative': self.tentative}


def read_calendar(assets):
    path = assets / DATE_CODE
    if sha(path) != read(assets / MISSES)['date_resolver']:
        raise ValueError('The archived calendar resolver has changed')
    spec = spec_from_file_location('pinned_event_calendar', path)
    module = module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def clock_value(match):
    minute, suffix = match['minute'], match['suffix']
    if minute is None and suffix is None:
        return None
    hour = int(match['hour'])
    if suffix:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + 12 * (suffix.casefold() == 'pm')
    elif hour >= 24:
        return None
    return f'{hour:02d}:{int(minute or 0):02d}'


def mentioned_clock(text, position, direction):
    """Read only a clock explicitly attached to the calendar expression."""
    start, end = (position, min(len(text), position + 32)) if direction == 'after' else (max(0, position - 32), position)
    surrounding = text[start:end]
    for match in CLOCK.finditer(surrounding):
        clock = clock_value(match)
        if clock is None:
            continue
        gap = surrounding[:match.start()] if direction == 'after' else surrounding[match.end():]
        if direction == 'before' and gap.strip() or direction == 'after' and not CONNECTIVE.fullmatch(gap):
            continue
        return start + match.start(), start + match.end(), clock
    return None


def bindings(message, calendar):
    """Bind each date to the smallest safe original clause that contains it."""
    if not calendar.CALENDAR_DATE.search(ISO_JOIN.sub(' ', message.text)):
        return
    for sentence in spans(message):
        text = sentence.quote
        pieces = [(piece.start(), piece.end()) for piece in CLAUSE_SPLIT.finditer(text)]
        start = 0
        for stop, resume in (*pieces, (len(text), len(text))):
            raw = text[start:stop]
            offset = sentence.start + start
            start = resume
            if len(terms(raw) - NOISE) < 2:
                continue
            date_text = ISO_JOIN.sub(' ', raw)
            for match in calendar.CALENDAR_DATE.finditer(date_text):
                left, right = match.span()
                prefix = raw[:left]
                modifier = MODIFIER.search(prefix) if match['weekday'] else None
                if modifier is not None and modifier[1].casefold() in {'next', 'this'}:
                    continue
                value = calendar.date_of(match, message.time)
                if value is None:
                    continue
                if modifier is not None:
                    gap = (message.time.weekday() - value.weekday()) % 7 or 7
                    value = message.time.date() - timedelta(days=gap)
                    left = modifier.start()
                clock = mentioned_clock(date_text, right, 'after') or mentioned_clock(date_text, left, 'before')
                if clock is not None:
                    left, right, short = min(left, clock[0]), max(right, clock[1]), clock[2]
                else:
                    short = None
                operator = RELATION.search(raw[:left])
                if operator:
                    relation = {'by': 'deadline', 'no later than': 'deadline', 'before': 'before',
                                'after': 'after', 'not before': 'not before', 'due': 'deadline',
                                'due on': 'deadline', 'since': 'since', 'on': 'on'}[' '.join(operator[1].casefold().split())]
                else:
                    relation = 'reported' if OBSERVED.search(raw) else 'scheduled or mentioned'
                yield EventTime(SourceSpan(message, offset, offset + len(raw)),
                                SourceSpan(message, offset + left, offset + right), value.isoformat(), short,
                                relation, bool(TENTATIVE.search(raw) or raw.rstrip().endswith('?')))


def normalize(text):
    return ' '.join(text.split())


def known_events(archive, resolver, passages, calendar):
    shown = defaultdict(set)
    for part in resolver.packets(passages):
        shown[part['node']].add(part['body'])
    return [entry for node, excerpts in shown.items() for entry in bindings(archive.transcript.by_node[node], calendar)
            if any(normalize(entry.clause.quote) in part for part in excerpts)]


def predicate_lemmas(doc):
    return {token.lemma_ for token in doc if token.pos_ == 'VERB' and token.lemma_ not in {'be', 'do', 'have'}}


def governing_event(entry, doc):
    """Resolve an expression to a source-local verb and keep its own argument tokens."""
    low = entry.expression.start - entry.clause.start
    high = entry.expression.end - entry.clause.start
    found = []
    for token in doc:
        if token.idx >= high or token.idx + len(token.text) <= low:
            continue
        for distance, head in enumerate(token.ancestors, 1):
            if head.pos_ == 'VERB':
                found.append((distance, abs(head.idx - token.idx), head.i, head))
                break
    if not found:
        return None
    _, _, _, event = min(found, key=lambda item: item[:3])
    tokens = []
    for token in event.subtree:
        if token.idx < high and token.idx + len(token.text) > low:
            continue
        if token != event and token.pos_ == 'VERB':
            continue
        if any(ancestor.pos_ == 'VERB' and ancestor != event for ancestor in token.ancestors
               if event in ancestor.ancestors):
            continue
        if token.pos_ not in {'SPACE', 'PUNCT'}:
            tokens.append(token.text)
    if len(tokens) < 2:
        return None
    point = entry.clause.start + event.idx
    return event.lemma_, tokens, [point, point + len(event.text)]


def ranker(archive, families, query, candidates, model, parser=None):
    normalized_question = f' {normalized(query)} '
    named = {scope for scope, title in archive.phase_labels.items()
             if len(title.split()) >= 2 and f' {title} ' in normalized_question}
    if not named:
        named = {scope for scope, title in archive.topic_labels.items()
                 if len(title.split()) >= 2 and f' {title} ' in normalized_question}
    scope_names = set().union(*(terms(' '.join(scope[:3])) for scope in named))
    scope_families = {families.get(scope, scope) for scope in named}
    query_terms = terms(QUESTION_FORMAT.sub(' ', query)) - NOISE
    focus = query_terms - scope_names or query_terms
    idf = archive.transcript.term_weights
    mass = sum(idf.get(word, 0) for word in sorted(focus)) or 1.0
    rows = []
    wants_clock = bool(CLOCK_REQUIRED.search(query))
    for entry in candidates:
        msg = entry.clause.message
        scope = archive.membership[msg.node]
        match = families.get(scope, scope) in scope_families
        lexical = sum(idf.get(term, 0) for term in sorted(terms(entry.clause.quote) & focus)) / mass
        before = (0.24 if match else -0.06 if named else 0.0) + lexical
        if wants_clock and not entry.clock:
            before -= 0.5
        requested = (EXPIRY.search(query) and entry.relation in ('deadline', 'before') or
                     REPORT.search(query) and entry.relation == 'reported')
        relation = (0.8 if wants_clock and entry.clock else 0.0) + (0.55 if requested else 0.0)
        if entry.tentative:
            relation -= 0.25
        head = f'{msg.channel} | {scope[1]} | {scope[2]} | {msg.author} ({msg.role})'
        rows.append((entry, before, relation, f'{head}\n{entry.clause.quote}', f'{head}\n{entry.masked()}'))
    rows.sort(key=lambda row: -row[1])
    rows = rows[:LIMIT]
    text = QUESTION_FORMAT.sub(' ', query)
    raw = model.score(text, [row[3] for row in rows]) if rows else []
    masked = model.score(text, [row[4] for row in rows]) if rows else []
    scores = {'lexical': [row[1] for row in rows], 'ordinary': raw, 'masked': masked,
              'event_relation': [score + rows[i][2] + 0.35 * rows[i][1] for i, score in enumerate(masked)]}
    predicates = {}
    if parser is not None:
        docs = parser.pipe([text, *(row[0].clause.quote for row in rows)])
        query_verbs = predicate_lemmas(next(docs))
        frames = [governing_event(row[0], doc) for row, doc in zip(rows, docs, strict=True)]
        active = [(i, frame) for i, frame in enumerate(frames) if frame is not None]
        scores['dependency'] = list(scores['event_relation'])
        if active:
            descriptions = [rows[i][4].partition('\n')[0] + '\n' + ' '.join(frame[1]) for i, frame in active]
            semantic = model.score(text, descriptions)
            for (i, (lemma, _, offsets)), phrase_score in zip(active, semantic, strict=True):
                predicates[i] = offsets
                scores['dependency'][i] = (0.62 * phrase_score + 0.38 * masked[i] + rows[i][2] +
                                            0.35 * rows[i][1] + 0.45 * (lemma in query_verbs))
    orders = {}
    for arm, values in scores.items():
        order = sorted(range(len(rows)), key=lambda n: -values[n])
        distinct = {}
        for index in order:
            entry = rows[index][0]
            item = entry.record()
            if arm == 'dependency' and index in predicates:
                item['predicate'] = predicates[index]
            distinct.setdefault((entry.value_key(), entry.clause.message.node), item)
        orders[arm] = list(distinct.values())[:8]
    return orders


def run(args):
    calendar = read_calendar(args.assets)
    old, source = base(args.assets)
    model, pins = minilm(args.assets)
    parser, syntax = None, None
    if args.syntax:
        import spacy

        parser = spacy.load('en_core_web_sm', exclude=('ner',))
        if (spacy.__version__, parser.meta['version']) != ('3.8.11', '3.8.0'):
            raise ValueError('Expected spaCy 3.8.11 and en_core_web_sm 3.8.0')
        syntax = {'spacy': spacy.__version__, 'model': parser.meta['version'],
                  'files': {name: sha(parser.path / name) for name in ('config.cfg', 'parser/model', 'tok2vec/model')}}
    args.output.mkdir(parents=True, exist_ok=True)
    packets = {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        families = PhaseRevisions(archive).membership
        for key, case in sorted(questions.items()):
            text = case.query.partition(': ')[2]
            if (DATE_QUESTION.search(text) or CLOCK_REQUIRED.search(text)) and not duration_intent(text):
                events = known_events(archive, resolver, old[key]['evidence'], calendar)
                packets[key] = {'events': len(events), 'arms': ranker(archive, families, text, events, model, parser)}
        print(domain, 'dated event rankings sealed', flush=True)
    file = args.output / 'events.json'
    write(file, packets)
    write(args.output / 'seal.json', {'source': sha(source), 'calendar': sha(args.assets / DATE_CODE),
                                      'rankings': sha(file), 'code': sha(Path(__file__)), 'model': pins, 'syntax': syntax, 'api_calls': 0})


def audit(args):
    import json

    root = args.output
    proof = read(root / 'seal.json')
    assert proof['code'] == sha(Path(__file__)) and proof['rankings'] == sha(root / 'events.json')
    old, source = base(args.assets)
    assert proof['source'] == sha(source)
    calendar = read_calendar(args.assets)
    packets = read(root / 'events.json')
    protected = set(read(args.assets / RESERVED)['cases'])
    never = {key for key, row in read(args.assets / MISSES)['cases'].items() if row['date']}
    previous = {row['case']: row['opened_context'] for row in map(json.loads, (args.assets / OLD).open())}
    groups, cases = defaultdict(lambda: defaultdict(Counter)), {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        scoped = ReviewSources(archive)
        for key in sorted(questions.keys() & packets.keys()):
            question = questions[key]
            answer = ISO_JOIN.sub(' ', question.answer)
            expected = calendar.explicit_calendar_day(answer)
            if expected is None:
                continue
            text = question.query.partition(': ')[2]
            clock_intent = bool(CLOCK_REQUIRED.search(text))
            clocks = {clock_value(match) for match in CLOCK.finditer(answer)} - {None}
            expected_clock = clocks.pop() if clock_intent and len(clocks) == 1 else None
            exact = lambda record: record['value'] == expected.isoformat() and (not expected_clock or record['clock'] == expected_clock)
            visible = defaultdict(list)
            for part in scoped.packets(old[key]['evidence']):
                visible[part['node']].append(part['body'])
            saved = packets[key]['arms']
            references = {name: records for name, records in saved.items()}
            references['older_deadline_index'] = [{'value': row['day'], 'clock': None} for row in previous.get(key, ())]
            cohorts = ['all', question.category]
            if key in protected:
                cohorts.append('reserved')
            if not old[key]['correct']:
                cohorts.append('historical_misses')
            if key in never:
                cohorts.append('never_correct_multihop')
            cases[key] = {'cohorts': cohorts, 'expected_date': expected.isoformat(), 'clock': expected_clock,
                          'arms': {}}
            for name, records in references.items():
                if name in saved:
                    for entry in records:
                        message = archive.transcript.by_node[entry['source']]
                        a, b = entry['clause']
                        c, d = entry['expression']
                        assert 0 <= a <= c < d <= b <= len(message.text)
                        if 'predicate' in entry:
                            start, end = entry['predicate']
                            assert a <= start < end <= b
                        assert any(normalize(message.text[a:b]) in part for part in visible[message.node])
                counts = {f'hit_{n}': any(exact(row) for row in records[:n]) for n in (1,3,8)}
                cases[key]['arms'][name] = counts
                for cohort in cohorts:
                    groups[cohort][name].update(total=1, available=bool(records), **counts)
    report = {'seal': sha(root / 'seal.json'), 'groups': groups, 'cases': cases, 'api_calls': 0}
    write(root / 'audit.json', report)
    print(groups.get('all', {}), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode', choices=('rank', 'audit'))
    for name in ('assets', 'dataset-dir', 'output'):
        cli.add_argument(f'--{name}', type=Path, required=True)
    cli.add_argument('--syntax', action='store_true')
    args = cli.parse_args()
    (run if args.mode == 'rank' else audit)(args)


if __name__ == '__main__':
    main()
