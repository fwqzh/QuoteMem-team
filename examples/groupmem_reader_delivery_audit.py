"""Replay sealed preview trials and trace which original messages reach the answerer."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from examples import groupmem_window_preview_reader_trial as trial
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_evidence_routes_trial import domain_config, read, sha, write
from quotemem_team.store import digest


RUN = 'groupmem-window-preview-reader-20261210'


def replay(assets, dataset):
    root = assets / RUN
    audit = read(root / 'audit.json')
    for name, expected in audit['sha256'].items():
        if sha(root / name) != expected:
            raise ValueError(f'Unverified input: {root / name}')
    protocol = read(root / 'protocol.json')
    trial_path = Path(trial.__file__)
    scope = assets / 'groupmem-scoped-followup-20261208'
    if sha(trial_path) != protocol['files']['wrapper'] or sha(scope / 'paired.py') != protocol['files']['engine']:
        raise ValueError('The preview trial wrapper or engine changed since the sealed run')
    sys.path.insert(0, str(scope))
    import paired as engine

    stored = {row['case']: row for row in engine.load_stream(root / 'pairs.jsonl')}
    receipts = engine.load_stream(root / 'requests.jsonl')
    hashes = {row['hash']: row for row in receipts}
    assert len(hashes) == len(receipts) == audit['response_replay'] == audit['saved_receipts']
    used = set()

    def receipt(case, stage, system, user, thinking, limit):
        stamp = digest([case, stage, system, user, thinking, limit])
        record = hashes[stamp]
        assert (record['case'], record['stage']) == (case, stage)
        used.add(stamp)
        return record['reply'], record['end']

    checked, offered = {}, {}
    with TemporaryDirectory(prefix='groupmem-delivery-replay-') as scratch:
        args = SimpleNamespace(assets=assets, dataset_dir=dataset, output=Path(scratch))
        _, prompts, parser, tasks, baseline, decks, regenerated = trial.prepare(args, engine)
        if read(args.output / 'protocol.json') != protocol or len(regenerated['cases']) != audit['complete']:
            raise ValueError('The prepared protocol differs from the paid run')
        assert tasks.keys() == stored.keys() == set(protocol['cases'])
        for case, saved in stored.items():
            context, prefixes = [], []

            def record_answer(question, passages, *, paired):
                context.append(passages)
                return answer_prompt(question, passages, paired=paired)

            def record_prefix(baseline, cited, count, cap):
                packed = reader_context(baseline, cited, count, cap)
                prefixes.append(packed)
                return packed

            answer_prompt, reader_context = trial.answer_prompt, trial.reader_context
            with patch.object(trial, 'answer_prompt', record_answer), patch.object(trial, 'reader_context', record_prefix):
                actual = engine.evaluate(case, prompts, parser, tasks[case], baseline[case], decks[case], receipt)
            assert actual == saved and len(context) == len(prefixes) == len(trial.ARMS)
            by_digest = {trial.legacy_digest(final): (prefix, final)
                         for prefix, final in zip(prefixes, context, strict=True)}
            checked[case] = {arm: by_digest[record['evidence_sha256']] for arm, record in saved['arms'].items()}
            offered[case] = {arm: {item.node for item in items} for arm, items in decks[case].items()}
    assert used == hashes.keys()
    return protocol, stored, checked, offered, len(used)


def audit(assets, dataset, output):
    protocol, stored, checked, offered, receipts = replay(assets, dataset)
    sys.path.insert(0, str(assets / 'groupmem-selection-fusion-20261208'))
    from measure import contains, literal_evidence

    original_name, window_name = trial.ARMS
    starting = read(assets / trial.STARTING)
    seal = {case: {arm: [trial.legacy_digest(packet) for packet in steps] for arm, steps in arms.items()}
            for case, arms in checked.items()}
    output.mkdir(parents=True, exist_ok=True)
    write(output / 'context-seal.json', seal)
    groups, cases = defaultdict(lambda: defaultdict(Counter)), {}
    for domain in trial.CORPORA:
        relevant = {case for case in stored if case.startswith(domain.lower() + '/')}
        if not relevant:
            continue
        archive, questions = domain_config(dataset, domain)
        scoped = ReviewSources(archive)
        tasks = {case: (domain, {'answer': questions[case].answer,
                                 'question': questions[case].query.partition(': ')[2]}) for case in relevant}
        references = literal_evidence(archive, relevant, tasks)
        for case in sorted(relevant):
            reference = references[case]
            matches = set().union(*reference.values())
            novel = (offered[case][window_name] - offered[case][original_name]) & matches
            group = 'diagnostic' if case in protocol['diagnostic'] else 'stratified'
            original_ids = {part['node'] for part in scoped.packets(checked[case][original_name][1])}
            cases[case] = {'group': group, 'novel_matching_ids': sorted(novel),
                           'starting_phrase': contains(starting[case]['passages'], reference), 'arms': {}}
            for arm, (prefix, final) in checked[case].items():
                row = stored[case]['arms'][arm]
                prefix_parts, final_parts = scoped.packets(prefix), scoped.packets(final)
                prefix_ids = {part['node'] for part in prefix_parts}
                final_ids = {part['node'] for part in final_parts}
                opened = set(row['opened'])
                matching_opened = novel & opened
                displayed = {part['node'] for part in final_parts
                             if part['node'] in novel and contains((part['body'],), reference)}
                values = {'opened_count': len(opened), 'opened_retained': len(opened & final_ids),
                          'opened_prefix': sorted(opened & prefix_ids), 'opened_omitted': sorted(opened - final_ids),
                          'matching_opened': sorted(matching_opened), 'matching_prefix': sorted(novel & prefix_ids),
                          'matching_delivered': sorted(displayed), 'matching_absent_from_original': sorted(displayed - original_ids),
                          'prefix_phrase': contains((part['body'] for part in prefix_parts), reference),
                          'final_phrase': contains((part['body'] for part in final_parts), reference),
                          'correct': row['correct']}
                cases[case]['arms'][arm] = values
                for cohort in ('all', group):
                    groups[cohort][arm].update(
                        questions=1, correct=values['correct'], any_opened_lost=bool(values['opened_omitted']),
                        opened=len(opened), retained=len(opened & final_ids), reference_available=bool(reference),
                        prefix_phrase=values['prefix_phrase'], final_phrase=values['final_phrase'],
                        matching_opened=bool(matching_opened), matching_in_prefix=bool(novel & prefix_ids),
                        matching_delivered=bool(displayed), new_matching_delivered=bool(displayed - original_ids),
                    )
    result = {'source_protocol': sha(assets / RUN / 'protocol.json'),
              'source_audit': sha(assets / RUN / 'audit.json'), 'context_seal': sha(output / 'context-seal.json'),
              'replayed_requests': receipts, 'api_calls': 0, 'groups': groups, 'cases': cases}
    write(output / 'audit.json', result)
    print(json.dumps(groups, indent=2))



def full_delivery(assets, dataset, output):
    """Check source visibility in both full answer streams without rerunning any model."""
    from examples.groupmem_answer_provenance import load_run, pinned_prompts

    sys.path.insert(0, str(assets / 'groupmem-selection-fusion-20261208'))
    from measure import contains, literal_evidence

    prompts, _ = pinned_prompts(dataset)
    older = load_run(assets / 'groupmem-minilm-full-20261210' / 'full', prompts)
    latest = load_run(assets / 'groupmem-best-current-full-20261210', prompts)
    answer_audit = assets / 'groupmem-best-current-full-20261210' / 'answer-receipt-audit.json'
    receipt_proof = read(answer_audit)
    assert receipt_proof['cases'] == receipt_proof['matched']['answer'] == receipt_proof['matched']['judge'] == 715
    assert receipt_proof['pairs'] == latest.proof['pairs.jsonl']
    assert receipt_proof['requests'] == latest.proof['requests.jsonl']
    assert older.rows.keys() == latest.rows.keys() and older.proof['provider'] == latest.proof['provider']
    rows, groups, matched = {}, defaultdict(Counter), defaultdict(Counter)
    for domain in trial.CORPORA:
        archive, tasks = domain_config(dataset, domain)
        masked = {key: (domain, {'answer': q.answer, 'question': q.query.partition(': ')[2]}) for key, q in tasks.items()}
        resolver = ReviewSources(archive)
        refs = literal_evidence(archive, tasks, masked)
        for key, question in tasks.items():
            reference = refs[key]
            row = {'category': question.category, 'searchable': bool(reference), 'arms': {}}
            for name, run in (('earlier', older), ('fresh', latest)):
                record = run.rows[key]
                context = record['evidence']
                assert record['evidence_sha256'] == trial.legacy_digest(context)
                displayed = resolver.packets(context)
                delivered = {entry['node'] for entry in displayed}
                opened = set(record['opened'])
                matching_ids = {entry['node'] for entry in displayed if contains((entry['body'],), reference)}
                row['arms'][name] = {'correct': record['correct'], 'opened': len(opened),
                                     'omitted': len(opened - delivered), 'matching_ids': sorted(matching_ids)}
            left, right = row['arms']['earlier'], row['arms']['fresh']
            visible = sum(bool(v['matching_ids']) for v in (left, right))
            wrong_both = not left['correct'] and not right['correct']
            for cohort in ('all', question.category):
                groups[cohort].update(total=1, wrong_both=wrong_both, searchable=bool(reference),
                                      earlier_omitted=left['omitted'], fresh_omitted=right['omitted'],
                                      earlier_any_omitted=bool(left['omitted']), fresh_any_omitted=bool(right['omitted']))
                if reference:
                    matched[cohort].update(searchable=1, visible_neither=visible == 0, visible_either=visible > 0,
                                           visible_both=visible == 2, wrong_both=wrong_both,
                                           wrong_both_visible_neither=wrong_both and visible == 0,
                                           wrong_both_visible_either=wrong_both and visible > 0,
                                           wrong_both_visible_both=wrong_both and visible == 2)
            rows[key] = row
    assert rows.keys() == latest.rows.keys()
    output.mkdir(parents=True, exist_ok=True)
    result = {'earlier': older.proof, 'fresh': latest.proof, 'fresh_receipt_audit': sha(answer_audit),
              'groups': groups, 'searchable_groups': matched, 'cases': rows, 'api_calls': 0}
    write(output / 'full-delivery.json', result)
    print(json.dumps({'overall': groups['all'], 'searchable': matched}, indent=2))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('assets', 'dataset-dir', 'output'):
        cli.add_argument(f'--{name}', required=True, type=Path)
    cli.add_argument('--full', action='store_true', help='audit both 715-case streams')
    args = cli.parse_args()
    check = full_delivery if args.full else audit
    check(args.assets.resolve(), args.dataset_dir.resolve(), args.output.resolve())


if __name__ == '__main__':
    main()
