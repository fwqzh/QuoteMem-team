"""Compare source-grounded action retrieval with a matched original-message baseline."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path
import sys

from examples.groupmem import CORPORA
from examples.groupmem_action_graph import ActionGraph, SKIP, interleave
from examples.groupmem_action_index import archive_index, load_parser
from examples.groupmem_bge_segments import reader_packet
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_context_repeat_trial import RESERVED
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_reader_coverage_trial import fast_tokenizer


BANK = 'groupmem-phase-branch-disambiguated-20261210'
CUTOFFS = (10, 26, 120)
ARMS = ('control', 'action', 'action_graph', 'hybrid_action', 'hybrid_graph')


def rank(args):
    baseline, source = base(args.assets)
    bank = args.assets / BANK
    seal, path = read(bank / 'seal.json'), bank / 'packets.json'
    assert seal['packets'] == sha(path)
    ordinary = read(path)
    helper = load_parser()
    token_count = fast_tokenizer(args.assets)
    inputs = {}
    outputs = {}
    for domain in CORPORA:
        archive, cases = domain_config(args.dataset_dir, domain)
        index = archive_index(args.index, domain, helper)
        graph = ActionGraph(archive, index)
        reader = ReviewSources(archive)
        inputs[domain] = sha(args.index / f'{domain.lower()}-seal.json')
        keys = sorted(cases)
        docs = helper.pipeline.pipe((cases[case].query.partition(': ')[2] for case in keys), batch_size=64)
        for case, doc in zip(keys, docs, strict=True):
            question = cases[case]
            base_packet = baseline[case]['evidence']
            visible = {row['node'] for row in reader.packets(base_packet)} | set(baseline[case]['opened'])
            original = [node for node in ordinary[case]['ranks']['hybrid'] if node not in visible][:CUTOFFS[-1]]
            predicates = {term.lemma_ for term in doc if term.pos_ == 'VERB' and term.lemma_ not in SKIP}
            role, linked, edges = graph.candidates(doc.text, question.asker, predicates, visible, original)
            rankings = {'control': original, 'action': role, 'action_graph': linked,
                        'hybrid_action': interleave(original, role)[:120],
                        'hybrid_graph': interleave(original, linked)[:120]}
            assert tuple(rankings) == ARMS
            packed = {}
            for mode, ranking in rankings.items():
                assert len(set(ranking)) == len(ranking) <= CUTOFFS[-1] and not visible.intersection(ranking)
                _, selected, increase = reader_packet(base_packet, ranking[:26], archive, token_count)
                assert 0 <= increase <= 1600 and len(selected) <= 10
                packed[mode] = [item['node'] for item in selected]
            links = {node: edge for node, edge in edges.items() if node in rankings['hybrid_graph'][:26]}
            outputs[case] = {'ranks': rankings, 'packed': packed, 'paths': links}
        print(domain, len(cases), 'action and source-link packs sealed', flush=True)
    assert len(outputs) == len(baseline) == 715
    out = args.output / 'packs.json'
    write(out, outputs)
    write(args.output / 'seal.json', {'packs': sha(out), 'baseline': sha(source), 'candidate_bank': sha(path),
                                      'action_indices': inputs, 'code': sha(Path(__file__)), 'api_calls': 0})


def audit(args):
    from measure import contains, literal_evidence

    seal = read(args.output / 'seal.json')
    pack = args.output / 'packs.json'
    baseline, source = base(args.assets)
    assert seal['packs'] == sha(pack) and seal['baseline'] == sha(source)
    packets = read(pack)
    blind = set(read(args.assets / RESERVED)['cases'])
    known = read(args.assets / 'groupmem-missing-relation-20261210/never-correct-audit.json')['cases']
    groups, cases = defaultdict(lambda: defaultdict(Counter)), {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        nodes = archive.transcript.by_node
        declarations = {key: (domain, {'question': case.query.partition(': ')[2], 'answer': case.answer})
                        for key, case in questions.items()}
        references = literal_evidence(archive, questions, declarations)
        for case in sorted(questions):
            original = resolver.packets(baseline[case]['evidence'])
            shown = {row['node'] for row in original} | set(baseline[case]['opened'])
            refs, packet = references[case], packets[case]
            candidate_origins = set().union(*refs.values()) - shown
            visible = contains((part['body'] for part in original), refs)
            labels = ['all', questions[case].category]
            if case in blind:
                labels.append('reserved')
            if case in known:
                labels.append('consistently_missed_multihop')
            if not baseline[case]['correct'] and not visible and candidate_origins:
                labels.append('historical_miss_with_unseen_literal_original')
            result = {}
            for arm, ranking in packet['ranks'].items():
                assert set(ranking) <= nodes.keys() and not shown.intersection(ranking)
                assert set(packet['packed'][arm]) <= set(ranking[:26])
                hits = {f'top{n}': sorted(candidate_origins.intersection(ranking[:n])) for n in CUTOFFS}
                hits['packed'] = sorted(candidate_origins.intersection(packet['packed'][arm]))
                result[arm] = hits
                for label in labels:
                    groups[label][arm].update(total=1, searchable=bool(candidate_origins),
                                              **{k: bool(v) for k,v in hits.items()})
            for path in packet['paths'].values():
                for role in ('first', 'second'):
                    record = path[role]
                    body = nodes[record['source']].text
                    left,right = record['evidence']
                    p,q = record['predicate']
                    assert 0 <= left <= p < q <= right <= len(body)
                assert path['first']['source'] != path['second']['source']
            cases[case] = {'cohorts': labels, 'arms': result, 'paths': len(packet['paths'])}
    write(args.output / 'audit.json', {'seal': sha(args.output / 'seal.json'), 'groups': groups,
                                       'cases': cases, 'api_calls': 0})
    print({label: {arm: tuple(count[field] for field in ('total', 'top26', 'packed'))
                   for arm,count in groups[label].items()} for label in ('all', 'reserved',
                                                                         'historical_miss_with_unseen_literal_original')})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode', choices=('rank', 'audit'))
    for name in ('assets', 'dataset-dir', 'index', 'output'):
        cli.add_argument(f'--{name}', required=True, type=Path)
    args = cli.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(args.assets.resolve() / 'groupmem-selection-fusion-20261208'))
    (rank if args.mode == 'rank' else audit)(args)


if __name__ == '__main__':
    main()
