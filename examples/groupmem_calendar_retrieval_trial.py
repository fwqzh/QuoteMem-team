"""Retrieve missing original event clauses from a scoped calendar index."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path

from examples import groupmem_event_time_trial as event_time
from examples.groupmem import CORPORA
from examples.groupmem_bridges import DATE_QUESTION
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_episode_index import normalized
from examples.groupmem_event_time_trial import (
    CLOCK_REQUIRED, EXPIRY, NOISE, QUESTION_FORMAT, REPORT, RESERVED, bindings, known_events, read_calendar,
)
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_phase_revisions import PhaseRevisions
from examples.temporal import duration_intent
from quotemem_team.search import terms


LIMIT = 8


class CalendarIndex:
    """Search original date bindings with source-local scope and role metadata."""
    def __init__(self, archive, calendar):
        self.archive = archive
        self.families = PhaseRevisions(archive).membership
        self.events, self.postings = [], defaultdict(list)
        for source in archive.transcript.by_node.values():
            for event in bindings(source, calendar):
                masked = terms(event.masked()) - NOISE - {'value'}
                i = len(self.events)
                self.events.append((event, len(masked)))
                for word in masked:
                    self.postings[word].append(i)

    def rank(self, question, evidence):
        text = QUESTION_FORMAT.sub(' ', question)
        phrase = f' {normalized(text)} '
        topics = {scope for scope, value in self.archive.phase_labels.items()
                  if len(value.split()) >= 2 and f' {value} ' in phrase}
        if not topics:
            topics = {scope for scope, value in self.archive.topic_labels.items()
                      if len(value.split()) >= 2 and f' {value} ' in phrase}
        scopes = {self.families.get(scope, scope) for scope in topics}
        query = terms(text) - NOISE
        scope_terms = set().union(*(terms(' '.join(scope[:3])) for scope in topics))
        focus = query - scope_terms or query
        weights = self.archive.transcript.term_weights
        scores, overlap = Counter(), Counter()
        for word in sorted(focus & self.postings.keys()):
            for i in self.postings[word]:
                scores[i] += weights[word]
                overlap[i] += 1
        already_shown = {(entry.clause.message.node, entry.expression.start) for entry in evidence}
        lexical, scoped = [], []
        expects_clock = bool(CLOCK_REQUIRED.search(question))
        asks_reported, asks_deadline = bool(REPORT.search(question)), bool(EXPIRY.search(question))
        mass = sum(weights.get(word, 0) for word in sorted(focus)) or 1
        for i, relevance in scores.items():
            event, size = self.events[i]
            node = event.clause.message.node
            if (node, event.expression.start) in already_shown or overlap[i] < min(2, len(focus)):
                continue
            scope = self.archive.membership[node]
            local = self.families.get(scope, scope) in scopes
            rank = relevance / (mass * (0.75 + 0.25 * size / 12))
            kind = (asks_deadline and event.relation in ('deadline', 'before') or
                    asks_reported and event.relation == 'reported')
            adjust = 0.38 * local + 0.19 * kind - 0.12 * event.tentative
            if expects_clock:
                adjust += 0.3 if event.clock else -0.5
            lexical.append((rank, i))
            scoped.append((rank + adjust, i))
        return {name: self._top(rows) for name, rows in (('corpus_lexical', lexical), ('corpus_event', scoped))}

    def _top(self, rows):
        result = {}
        for _, i in sorted(rows, key=lambda item: (-item[0], item[1])):
            event = self.events[i][0]
            result.setdefault((event.clause.message.node, event.value_key()), event.record())
            if len(result) >= LIMIT:
                break
        return list(result.values())


def rank(args):
    calendar = read_calendar(args.assets)
    baseline, source = base(args.assets)
    args.output.mkdir(parents=True, exist_ok=True)
    results, coverage = {}, {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        indexed, resolver = CalendarIndex(archive, calendar), ReviewSources(archive)
        coverage[domain] = len(indexed.events)
        for key, case in sorted(questions.items()):
            question = case.query.partition(': ')[2]
            if (DATE_QUESTION.search(question) or CLOCK_REQUIRED.search(question)) and not duration_intent(question):
                visible = known_events(archive, resolver, baseline[key]['evidence'], calendar)
                results[key] = indexed.rank(question, visible)
        print(domain, coverage[domain], 'original calendar bindings', flush=True)
    write(args.output / 'ranks.json', results)
    write(args.output / 'seal.json', {'source': sha(source), 'rankings': sha(args.output / 'ranks.json'),
                                      'code': sha(Path(__file__)), 'extractor': sha(Path(event_time.__file__)),
                                      'calendar': sha(args.assets / event_time.DATE_CODE), 'counts': coverage, 'api_calls': 0})


def audit(args):
    baseline, source = base(args.assets)
    proof = read(args.output / 'seal.json')
    assert proof['source'] == sha(source) and proof['rankings'] == sha(args.output / 'ranks.json')
    assert proof['code'] == sha(Path(__file__)) and proof['extractor'] == sha(Path(event_time.__file__))
    assert proof['calendar'] == sha(args.assets / event_time.DATE_CODE)
    ranks = read(args.output / 'ranks.json')
    calendar = read_calendar(args.assets)
    reserved = set(read(args.assets / RESERVED)['cases'])
    audit_rows, groups = {}, defaultdict(lambda: defaultdict(Counter))
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        for key in sorted(questions.keys() & ranks.keys()):
            answer = calendar.explicit_calendar_day(questions[key].answer)
            if not answer:
                continue
            visible = known_events(archive, resolver, baseline[key]['evidence'], calendar)
            shown = {event.value for event in visible}
            expected = answer.isoformat()
            cohorts = ['all', questions[key].category]
            if not baseline[key]['correct']:
                cohorts.append('historical_misses')
            if key in reserved:
                cohorts.append('reserved')
            details = audit_rows[key] = {'visible': expected in shown, 'cohorts': cohorts, 'arms': {}}
            for arm, packets in ranks[key].items():
                for record in packets:
                    msg = archive.transcript.by_node[record['source']]
                    offsets = record['expression']
                    possible = [event for event in bindings(msg, calendar)
                                if [event.expression.start, event.expression.end] == offsets]
                    assert any(event.record() == record for event in possible)
                    assert all((event.clause.message.node, event.expression.start) != (msg.node, offsets[0]) for event in visible)
                hit = {f'hit{n}': [record['source'] for record in packets[:n] if record['value'] == expected]
                       for n in (1, 3, LIMIT)}
                details['arms'][arm] = hit
                for cohort in cohorts:
                    groups[cohort][arm].update(total=1, visible=expected in shown, available=bool(packets),
                                               **{name: bool(values) for name, values in hit.items()},
                                               novel_date=bool(hit[f'hit{LIMIT}']) and expected not in shown)
    write(args.output / 'audit.json', {'seal': sha(args.output / 'seal.json'), 'groups': groups,
                                       'cases': audit_rows, 'api_calls': 0})
    print(groups['all'], flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode', choices=('rank', 'audit'))
    for name in ('assets', 'dataset-dir', 'output'):
        cli.add_argument(f'--{name}', type=Path, required=True)
    args = cli.parse_args()
    (rank if args.mode == 'rank' else audit)(args)


if __name__ == '__main__':
    main()
