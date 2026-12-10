"""Test whether event-bound calendar notes improve the unchanged DeepSeek reader."""

import argparse
from collections import defaultdict
from decimal import Decimal
import fcntl
from pathlib import Path
from random import Random
import sys

from examples import groupmem_event_time_trial as event_time
from examples.groupmem import CORPORA, REVISION
from examples.groupmem_answer_provenance import MODEL, PROVIDER, legacy_digest, pinned_prompts
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from quotemem_team.store import digest


LEDGER = 'groupmem-missing-relation-20261210'
CANDIDATES = 'groupmem-event-time-syntax-20261210'
CAP, TOTAL = Decimal('5.00'), Decimal('850')
ARMS = ('original', 'lexical', 'dependency')
SIZES = {'temporal': 18, 'multi_hop': 18}
SEED = 2026121120
HEADER = (
    'Calendar references from already displayed original messages. Match the exact action, person and scope '
    'to the question before using a value. Dates are resolved using each quoted message time. '
    'Where a date is stated as before or on a day, preserve that distinction. A proposal remains provisional.'
)


def build_notes(records, known, measure):
    notes, used = [], set()
    for record in records:
        key = record['source'], tuple(record['expression'])
        entry = known[key]
        assert entry.record() == {k: v for k, v in record.items() if k != 'predicate'}
        if entry.value_key() in used:
            continue
        used.add(entry.value_key())
        message = entry.clause.message
        quote = event_time.normalize(entry.clause.quote)
        state = ' | proposal or open question' if entry.tentative else ''
        notes.append(f"{message.node} | {message.timestamp} | {entry.relation} | {entry.value_key()}{state}\n{quote}")
        if len(notes) == 2:
            break
    note = '\n\n'.join([HEADER, *notes])
    assert notes and measure([note]) <= 400
    return note


def prepare(args, engine):
    prior = args.assets / LEDGER
    ledger, ledger_protocol = read(prior / 'audit.json'), read(prior / 'protocol.json')
    assert ledger['complete'] == ledger['expected'] == 48
    for name, fingerprint in ledger['sha256'].items():
        assert sha(prior / name) == fingerprint
    spent = Decimal(ledger['cumulative_upper_cny'])
    assert spent + CAP <= TOTAL
    root = args.assets / CANDIDATES
    proof = read(root / 'seal.json')
    source = root / 'events.json'
    assert proof['rankings'] == sha(source) and proof['code'] == sha(Path(event_time.__file__))
    assert proof['syntax']['model'] == '3.8.0'
    candidates = read(source)
    rows, file = base(args.assets)
    assert proof['source'] == sha(file)
    excluded = (set(ledger_protocol['cases']) | set(read(args.assets / event_time.RESERVED)['cases']) |
                set(read(args.assets / event_time.MISSES)['cases']))
    groups = defaultdict(list)
    for key, pair in candidates.items():
        if key in excluded or rows[key]['category'] not in SIZES:
            continue
        left, right = (pair['arms'][arm] for arm in ('lexical', 'dependency'))
        if left and right and (left[0]['value'], left[0]['clock']) != (right[0]['value'], right[0]['clock']):
            groups[rows[key]['category']].append(key)
    rng = Random(SEED)
    selected = [key for tag in sorted(SIZES) for key in rng.sample(sorted(groups[tag]), SIZES[tag])]
    rng.shuffle(selected)
    calendar = event_time.read_calendar(args.assets)
    count = fast_tokenizer(args.assets)
    prompts, parser = pinned_prompts(args.dataset_dir)
    assert legacy_digest(prompts) == ledger_protocol['prompts_sha256']
    tasks, references, packets = {}, {}, {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        for key in sorted(questions.keys() & set(selected)):
            case, original = questions[key], rows[key]
            prefix = original['evidence']
            known = {(entry.clause.message.node, (entry.expression.start, entry.expression.end)): entry
                     for entry in event_time.known_events(archive, resolver, prefix, calendar)}
            assert legacy_digest(prefix) == original['evidence_sha256']
            tasks[key] = {'question': case.query.partition(': ')[2], 'asking_user_id': case.asker, 'answer': case.answer}
            references[key] = {'category': case.category, 'correct': original['correct']}
            packets[key] = {'original': {'context': prefix, 'extra_tokens': 0, 'new_nodes': []}}
            for arm in ('lexical', 'dependency'):
                annotation = build_notes(candidates[key]['arms'][arm], known, count)
                context = [*prefix, annotation]
                delta = count(context) - count(prefix)
                assert 0 < delta <= 410
                packets[key][arm] = {'context': context, 'extra_tokens': delta, 'new_nodes': []}
    assert packets.keys() == tasks.keys() == references.keys() == set(selected) and len(selected) == 36
    provider_file = args.assets / PROVIDER
    assert sha(provider_file) == ledger_protocol['files']['provider']
    provider = engine.load('calendar_pinned_provider', provider_file)
    provider.CAP, provider.peak = int(CAP * engine.UNITS), lambda now: True
    assert provider.MODEL == MODEL
    engine.ARM, engine.OUT, engine.CAP, engine.TOTAL = ARMS, args.output, CAP, TOTAL
    manifest = {'cases': selected, 'dataset': REVISION, 'model': MODEL, 'arms': ARMS, 'seed': SEED,
                'eligible': {tag: len(groups[tag]) for tag in sorted(SIZES)}, 'sizes': SIZES,
                'prior_cny': str(spent), 'run_cap_cny': str(CAP), 'project_cap_cny': str(TOTAL),
                'prior_ledger': sha(prior / 'audit.json'), 'source': sha(file), 'rankings': sha(source),
                'prompts_sha256': legacy_digest(prompts), 'packet_hashes': {key: digest(p) for key,p in packets.items()},
                'files': {'runner': sha(Path(__file__)), 'engine': sha(Path(engine.__file__)), 'provider': sha(provider_file)},
                'cohort': 'dated questions selected by disagreement in top normalized values without consulting outcome or references'}
    write(args.output / 'protocol.json', manifest)
    print(f'Sealed {len(selected)} calendar-question pairs under CNY {CAP}.', flush=True)
    return provider, prompts, parser, tasks, references, packets, manifest


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode', choices=('preflight', 'live', 'audit'))
    for field in ('assets', 'dataset-dir', 'output'):
        cli.add_argument(f'--{field}', required=True, type=Path)
    cli.add_argument('--key-file', type=Path)
    args = cli.parse_args()
    if args.mode == 'live' and not args.key_file:
        cli.error('live mode requires --key-file')
    args.assets = args.assets.resolve()
    sys.path.insert(0, str(args.assets / 'groupmem-scoped-followup-20261208'))
    import paired as engine

    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        prepared = prepare(args, engine)
        if args.mode == 'preflight':
            return 0
        if args.mode == 'live' and not engine.live(prepared, args.key_file, 6, len(prepared[-1]['cases'])):
            return 2
        return 0 if engine.audit(prepared) else 1


if __name__ == '__main__':
    raise SystemExit(main())
