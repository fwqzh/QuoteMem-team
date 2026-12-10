"""Compare broad original-phase search with reply and revision-aware ranking."""

import argparse
from collections import Counter, defaultdict
from itertools import islice
import json
from pathlib import Path
import sys

import numpy as np

from examples.groupmem import CORPORA
from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_contrastive_previews_trial import (
    DEPTH, KEEP, LIMIT, MISS_AUDIT, PREVIEWS, events, interleave, original_preview, pack, preview_meter,
)
from examples.groupmem_episode_index import GENERIC_LABEL, normalized
from examples.groupmem_evidence_paths import EvidencePaths
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_phase_revisions import EARLIER, PhaseRevisions
from examples.groupmem_reader_coverage_trial import minilm
from examples.groupmem_revision_documents import replacement_document
from examples.groupmem_revision_probe import segment_max, source_vectors
from examples.groupmem_updates import update_query
from examples.groupmem_window_preview_trial import preview_score
from quotemem_team.search import terms


PRIOR = 'groupmem-contrastive-previews-20261210'
RESERVED = 'groupmem-candidate-choice-20261206/fresh/frozen-cohort.json'
ANCHORS = 24
PHASE_LIMIT = 5
ARMS = ('hybrid', 'phase', 'phase_lineage', 'hybrid_phase', 'hybrid_lineage')


class PhaseBranches:
    def __init__(self, archive):
        self.archive = archive
        self.index = archive.transcript
        self.graph = EvidencePaths(self.index)
        self.versions = PhaseRevisions(archive)
        self.parents = {node: message.node for node, message in self.graph.parent.items()}
        self.lineage = {}
        for node in self.graph.roots:
            if node in self.parents:
                self.lineage[node] = (node, *self.lineage[self.parents[node]])
            else:
                self.lineage[node] = (node,)
        self.replacements = {node for node, item in self.index.by_node.items()
                             if replacement_document(item, discourse=True) is not None}

    def scopes(self, question, anchors):
        mass = Counter()
        authors = defaultdict(set)
        for rank, node in enumerate(anchors):
            key = self.archive.membership[node]
            mass[key] += 1 / (1 + rank / 5)
            authors[key].add(self.index.by_node[node].author)
        request = ' ' + normalized(question) + ' '
        named = defaultdict(list)
        for key, label in self.archive.phase_labels.items():
            if len(terms(label) - GENERIC_LABEL) >= 2 and f' {label} ' in request:
                named[label].append(key)
        for keys in named.values():
            for key in keys:
                if len(keys) == 1 or key in mass:
                    mass[key] += 2.0
        if update_query(question) and not EARLIER.search(question):
            for key, relevance in sorted(mass.items()):
                for successor in self.versions.families.get(key, ()):
                    mass[successor] += 0.7 * relevance
        return sorted(mass, key=lambda key: (-mass[key] - 0.1 * len(authors[key]), key))[:PHASE_LIMIT]

    def anchoring(self, anchors):
        """Preindex distances from the finitely many advertised originals."""
        ancestors = {}
        for rank, node in enumerate(anchors):
            item = self.index.by_node[node]
            for hops, parent in enumerate(self.lineage[node]):
                ancestors.setdefault(parent, []).append((rank, hops, item.time))
        return ancestors

    def queues(self, question, anchors, seen, signals):
        strong = terms(question) - SEARCH_NOISE
        current = update_query(question)
        earlier = bool(EARLIER.search(question))
        rank_hints = self.anchoring(anchors)
        same_scope, with_lineage = [], []
        scopes = self.scopes(question, anchors)
        weights = self.index.term_weights
        for scope in scopes:
            episode = self.archive.episodes[scope]
            query = strong - terms(' '.join(scope[:3])) or strong
            mass = sum(weights.get(word, 0) for word in sorted(query)) or 1
            ranked = []
            for item in episode.messages:
                node = item.node
                if node in seen:
                    continue
                lexical = sum(weights[word] for word in sorted(item.words & query)) / mass
                score = 0.7 * signals[node] + 0.3 * lexical
                links = self.lineage[node]
                related = ((rank, depth + distance, old_time) for distance, ancestor in enumerate(links)
                           for rank, depth, old_time in rank_hints.get(ancestor, ()))
                closeness = max((max(0.5, 1 - rank / ANCHORS) * (
                    1.15 if current and (item.time < stamp if earlier else item.time > stamp) else 1.0
                ) / (hops + 1) for rank, hops, stamp in related), default=0.0)
                proposal = 0.11 * (current and not earlier and node in self.replacements)
                ranked.append((score, score + 0.23 * closeness + proposal, node))
            for position, bank in ((0, same_scope), (1, with_lineage)):
                bank.append([entry[2] for entry in sorted(ranked, key=lambda row: (-row[position], row[2]))[:DEPTH]])
        return scopes, interleave(*same_scope)[:DEPTH], interleave(*with_lineage)[:DEPTH]


def run(args):
    prior = args.assets / PRIOR
    source = args.assets / PREVIEWS
    proof, bank_path = read(prior / 'seal.json'), prior / 'packets.json'
    assert proof['previews'] == sha(source) and proof['packets'] == sha(bank_path)
    previous = read(bank_path)
    originals = {row['case']: row for row in map(json.loads, source.open())}
    args.output.mkdir(parents=True, exist_ok=True)
    receipts, packets = {}, {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        graph = PhaseBranches(archive)
        nodes, _, owner, vectors, queries, vector_proof = source_vectors(args, archive, domain, questions)
        event_values, event_owner, event_proof = events(args, domain, nodes, queries)
        dense = queries @ vectors.T
        receipts[domain] = {'dense': vector_proof, 'events': event_proof, 'links': len(graph.parents),
                            'explicit_phase_families': len(graph.versions.families)}
        for i, case in enumerate(sorted(questions)):
            previews = [item['id'] for item in originals[case]['ids']]
            visible = set(previews)
            seeds = previews[:ANCHORS]
            baseline = previous[case]['hybrid']['rank']
            assert len(baseline) == DEPTH and not (set(baseline) & visible)
            semantic = segment_max(dense[i], owner, len(nodes))
            contextual = segment_max(event_values[i], event_owner, len(nodes))
            score = 0.60 * semantic + 0.40 * np.maximum(contextual, semantic)
            scopes, phase, lineage = graph.queues(questions[case].query.partition(': ')[2], seeds,
                                                   visible, dict(zip(nodes, score, strict=True)))
            packets[case] = {'scopes': scopes, 'ranks': {
                'hybrid': baseline, 'phase': phase, 'phase_lineage': lineage,
                'hybrid_phase': list(islice(interleave(baseline, phase), DEPTH)),
                'hybrid_lineage': list(islice(interleave(baseline, lineage), DEPTH)),
            }}
            assert tuple(packets[case]['ranks']) == ARMS
        print(domain, len(questions), 'phase rankings sealed', flush=True)
    assert packets.keys() == originals.keys() and len(packets) == 715
    result = args.output / 'packets.json'
    write(result, packets)
    write(args.output / 'seal.json', {'packets': sha(result), 'previews': sha(source), 'control': sha(bank_path),
                                      'version': sha(Path(__file__)), 'domains': receipts, 'api_calls': 0})


def audit(args):
    from measure import literal_evidence

    path = args.output / 'packets.json'
    proof = read(args.output / 'seal.json')
    source = args.assets / PREVIEWS
    assert proof['packets'] == sha(path) and proof['previews'] == sha(source)
    assert proof['control'] == sha(args.assets / PRIOR / 'packets.json')
    diagnostics = read(args.assets / MISS_AUDIT)
    assert diagnostics['previews'] == proof['previews']
    missed = {key for key, item in diagnostics['cases'].items()
              if item['failure_location'] == 'matching_original_outside_preview_deck'}
    assert len(missed) == 54
    held = set(read(args.assets / RESERVED)['cases'])
    baseline, pairs = base(args.assets)
    packets = read(path)
    originals = {row['case']: {item['id'] for item in row['ids']} for row in map(json.loads, source.open())}
    groups, detail = defaultdict(lambda: defaultdict(Counter)), {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        fields = {key: (domain, {'answer': q.answer, 'question': q.query.partition(': ')[2]}) for key, q in questions.items()}
        references = literal_evidence(archive, questions, fields)
        for case in sorted(questions):
            all_hits = set().union(*references[case].values())
            allowed = all_hits - originals[case]
            data = packets[case]
            scopes = set(map(tuple, data['scopes']))
            covered = any(archive.membership[node] in scopes for node in allowed)
            cohorts = ['all']
            if case in missed:
                cohorts.append('missed_decks')
            if allowed and not baseline[case]['correct']:
                cohorts.append('historical_misses_with_candidates')
            if case in held:
                cohorts.append('reserved')
            detail[case] = {}
            for name, ranks in data['ranks'].items():
                assert len(set(ranks)) == len(ranks) <= DEPTH and not (set(ranks) & originals[case])
                if name in ('phase', 'phase_lineage'):
                    assert all(archive.membership[node] in scopes for node in ranks)
                hits = {k: [node for node in ranks[:k] if node in allowed] for k in (26, 100, DEPTH)}
                base_ranks = data['ranks']['hybrid']
                before = {k: bool(allowed.intersection(base_ranks[:k])) for k in hits}
                detail[case][name] = hits
                for cohort in cohorts:
                    stats = groups[cohort][name]
                    stats.update(total=1, searchable=bool(allowed), in_scopes=covered)
                    for k, hit in hits.items():
                        stats[f'hit{k}'] += bool(hit)
                        stats[f'gained{k}'] += bool(hit) and not before[k]
                        stats[f'lost{k}'] += before[k] and not hit
    write(args.output / 'audit.json', {'rankings': sha(path), 'best_archive': sha(pairs),
                                       'groups': groups, 'cases': detail, 'api_calls': 0})
    print(json.dumps(groups, indent=2), flush=True)



def previews(args):
    """Compare one mixed bank with the earlier exact-window MiniLM control."""
    bank = args.output / 'packets.json'
    proof = read(args.output / 'seal.json')
    control = args.assets / 'groupmem-window-preview-20261210'
    plan, seal = read(control / 'plan.json'), read(control / 'seal.json')
    source = args.assets / PREVIEWS
    assert proof['version'] == sha(Path(__file__)) and proof['packets'] == sha(bank)
    assert proof['previews'] == plan['original'] == sha(source) and seal['plan'] == sha(control / 'plan.json')
    originals = {row['case']: row for row in map(json.loads, source.open())}
    selected = set(plan['diagnostic']) | set(plan['stratified'])
    packets = read(bank)
    meter = preview_meter(args.assets)
    engine, calibration = minilm(args.assets)
    assert calibration == plan['model'] and len(selected) == 102
    rival = {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        for case in sorted(questions.keys() & selected):
            path = control / domain.lower() / f'{questions[case].case_id}.json'
            assert seal['domains'][domain][case] == sha(path)
            prior = read(path)
            assert prior['plan'] == seal['plan']
            old = originals[case]
            frozen = [original_preview(archive, entry) for entry in old['ids']]
            question = questions[case].query.partition(': ')[2]
            words = terms(question) - SEARCH_NOISE
            assert packets[case]['ranks']['hybrid'] == prior['arms']['hybrid']['rank']
            _, ranked, spans = preview_score(engine, archive, question, packets[case]['ranks']['hybrid_lineage'])
            candidate = pack(archive, frozen, ranked, words, {}, meter, old['tokens'], spans_by_node=spans)
            rival[case] = {'control': prior['arms']['minilm_spans_visible']['preview'], 'phase_lineage': candidate,
                           'rank': ranked, 'control_rank': prior['arms']['minilm_spans_visible']['rank']}
        print(domain, 'matched MiniLM previews sealed', flush=True)
    assert rival.keys() == selected
    path = args.output / 'previews.json'
    write(path, rival)
    write(args.output / 'previews-seal.json', {'preview_sets': sha(path), 'banks': sha(bank),
                                              'control': sha(control / 'seal.json'), 'original': sha(source)})


def preview_audit(args):
    from measure import contains, literal_evidence

    path = args.output / 'previews.json'
    proof = read(args.output / 'previews-seal.json')
    control = args.assets / 'groupmem-window-preview-20261210'
    plan = read(control / 'plan.json')
    assert sha(path) == proof['preview_sets'] and sha(control / 'seal.json') == proof['control']
    assert proof['banks'] == sha(args.output / 'packets.json') and proof['original'] == sha(args.assets / PREVIEWS)
    cards = read(path)
    originals = {row['case']: row for row in map(json.loads, (args.assets / PREVIEWS).open())}
    measure = preview_meter(args.assets)
    diagnostic = set(plan['diagnostic'])
    scores, cases = defaultdict(lambda: defaultdict(Counter)), {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        keys = questions.keys() & cards.keys()
        tasks = {key: (domain, {'answer': questions[key].answer, 'question': questions[key].query.partition(': ')[2]})
                 for key in keys}
        reference = literal_evidence(archive, keys, tasks)
        for key in sorted(keys):
            ref = reference[key]
            ids = set().union(*ref.values())
            cohort = 'diagnostic' if key in diagnostic else 'stratified'
            ordered = cards[key]
            result = {}
            for arm, ranking in (('control', 'control_rank'), ('phase_lineage', 'rank')):
                source = ordered[arm]
                assert source[:KEEP] == originals[key]['ids'][:KEEP]
                assert len(source) == len({item['id'] for item in source}) <= LIMIT
                rendered = [original_preview(archive, item) for item in source]
                assert measure('\n'.join(preview.render() for preview in rendered)) <= originals[key]['tokens']
                matched = [item.node for item in rendered if item.node in ids and contains((item.quote.quote,), ref)]
                result[arm] = {'first26': bool(ids.intersection(ordered[ranking][:26])),
                               'offered': any(item.node in ids for item in rendered), 'shown': bool(matched),
                               'shown_ids': matched}
                scores[cohort][arm].update(total=1, searchable=bool(ref), first26=result[arm]['first26'],
                                           offered=result[arm]['offered'], shown=bool(matched))
            for measure_key in ('first26', 'offered', 'shown'):
                baseline, candidate = (result[arm][measure_key] for arm in ('control', 'phase_lineage'))
                scores[cohort]['paired'].update({f'{measure_key}_gain': candidate and not baseline,
                                                 f'{measure_key}_loss': baseline and not candidate})
            cases[key] = {'cohort': cohort, 'arms': result}
    assert cases.keys() == cards.keys()
    write(args.output / 'preview-audit.json', {'preview_seal': sha(args.output / 'previews-seal.json'),
                                              'groups': scores, 'cases': cases, 'api_calls': 0})
    print(json.dumps(scores, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('rank', 'audit', 'previews', 'preview-audit'))
    for option in ('assets', 'dataset-dir', 'output'):
        parser.add_argument(f'--{option}', required=True, type=Path)
    args = parser.parse_args()
    args.assets = args.assets.resolve()
    sys.path.insert(0, str(args.assets / 'groupmem-selection-fusion-20261208'))
    {'rank': run, 'audit': audit, 'previews': previews, 'preview-audit': preview_audit}[args.mode](args)


if __name__ == '__main__':
    main()
