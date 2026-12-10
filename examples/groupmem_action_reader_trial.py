"""Evaluate raw linked evidence and explicit action relationships with DeepSeek."""

import argparse
from collections import defaultdict
from decimal import Decimal
import fcntl
from pathlib import Path
from random import Random
import sys

from examples.groupmem import CORPORA, REVISION
from examples.groupmem_action_graph import SKIP
from examples.groupmem_episode_index import normalized
from examples.groupmem_answer_provenance import MODEL, PROVIDER, legacy_digest, pinned_prompts
from examples.groupmem_bge_segments import reader_packet
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_context_repeat_trial import RESERVED
from examples.groupmem_evidence_paths import artifact_links
from examples.groupmem_evidence_routes_trial import base, domain_config, read, sha, write
from examples.groupmem_phase_revisions import PhaseRevisions
from examples.groupmem_reader_coverage_trial import fast_tokenizer
from quotemem_team.search import terms
from quotemem_team.store import digest


CAP, TOTAL = Decimal('7.00'), Decimal('850')
ARMS = ('original', 'linked_quotes', 'action_roles')
ROSTER = {'multi_hop': 16, 'knowledge_update': 16, 'term_ambiguity': 16}
INDEX = 'groupmem-action-graph-20261210/evaluation'
LEDGER = 'groupmem-calendar-reader-20261210'
SEED = 2026121237
EDGE_NAMES = {'reply': 'Direct reply with common action wording', 'artifact': 'Same original artifact link',
              'shared object wording': 'Shared object wording within the same discussion scope'}


def proof_text(row, message, structured):
    a, b = row['evidence']
    c, d = row['predicate']
    assert 0 <= a <= c < d <= b <= len(message.text)
    find = lambda ranges: ' | '.join(' '.join(message.text[left:right].split()) for left,right in ranges)
    quote = ' '.join(message.text[a:b].split())
    raw = f"{message.node} | {message.timestamp} | {message.author} ({message.role})\n{quote}"
    if not structured:
        return raw
    roles = []
    actor = find(row['actors'])
    obj = find(row['objects'])
    if actor:
        roles.append(f'Actor in clause: {actor[:180]}')
    roles.append(f'Action wording: {message.text[c:d]}')
    if obj:
        roles.append(f'Object or complement: {obj[:180]}')
    roles.append(f"Wording: {row['status']}" + (' with condition' if row['conditional'] else ''))
    return raw + '\n' + '\n'.join(roles)


def verify_path(path, archive, aliases):
    first, second = path['first'], path['second']
    x, y = (archive.transcript.by_node[row['source']] for row in (first,second))
    if x.node == y.node:
        return False
    kind = path['edge']
    if kind == 'reply':
        older, newer = sorted((x,y), key=lambda row: row.time)
        return (older.channel == newer.channel and older.time < newer.time and newer.parent == older.node
                and bool(first['verb'] == second['verb'] or set(first['theme']) & set(second['theme'])))
    if kind == 'artifact':
        a, b = first['evidence']
        c, d = second['evidence']
        return bool(set(artifact_links(x.text[a:b])) & set(artifact_links(y.text[c:d])))
    if kind == 'shared object wording':
        left, right = archive.membership[x.node], archive.membership[y.node]
        return aliases.get(left,left) == aliases.get(right,right) and len(set(first['theme']) & set(second['theme'])) >= 2
    return False


def qualified_paths(question, packet, archive, aliases):
    proposals = packet['paths']
    index = archive.transcript
    phrase = f' {normalized(question)} '
    scopes = {aliases.get(key,key): label for key,label in archive.phase_labels.items()
              if len(label.split()) >= 2 and f' {label} ' in phrase}
    if not scopes:
        scopes = {aliases.get(key,key): label for key,label in archive.topic_labels.items()
                  if len(label.split()) >= 2 and f' {label} ' in phrase}
    query = terms(question) - SKIP - {'current', 'currently', 'approach', 'handling', 'specific'}
    focus = query - terms(' '.join(scopes.values())) or query
    weights = index.term_weights
    mass = sum(weights.get(word, 0) for word in sorted(focus)) or 1
    paths = []
    for rank, node in enumerate(packet['ranks']['hybrid_graph'][:26]):
        path = proposals.get(node)
        if path is None or not verify_path(path, archive, aliases):
            continue
        score = []
        for row in (path['first'], path['second']):
            message = index.by_node[row['source']]
            clause = message.text[slice(*row['evidence'])]
            scope = archive.membership[message.node]
            if scopes and aliases.get(scope,scope) not in scopes and not any(label in normalized(clause) for label in scopes.values()):
                break
            overlap = terms(clause) & focus
            aligned = (set(row['theme']) & focus) | ({row['verb']} & focus)
            score.append((sum(weights.get(word, 0) for word in sorted(overlap)) +
                          0.25 * sum(weights.get(word, 0) for word in sorted(aligned))) / mass)
        if len(score) != 2 or max(score) < 0.24 or min(score) == 0:
            continue
        first, second = path['first'], path['second']
        if (path['edge'] == 'shared object wording' and first['verb'] != second['verb'] and
                not set(first['actor_ids']).intersection(second['actor_ids'])):
            continue
        confidence = max(score) + 0.5 * min(score) + 0.15 * (path['edge'] == 'reply')
        paths.append((-confidence, rank, path))
    return [path for _, _, path in sorted(paths)]


def paired_context(question, packet, prefix, archive, viewer, aliases, measure, visible):
    index = archive.transcript.by_node
    for path in qualified_paths(question, packet, archive, aliases):
        ordered = sorted((path['first'], path['second']), key=lambda record: index[record['source']].time)
        pair_ids = {row['source'] for row in ordered}
        priority = [row['source'] for row in ordered if row['source'] not in visible]
        if not priority:
            continue
        raw_excerpt = []
        structure = []
        for record in ordered:
            message = index[record['source']]
            raw_excerpt.append(proof_text(record, message, False))
            structure.append(proof_text(record, message, True))
        cue = (f"Candidate comparison from original messages. Relation observed: {EDGE_NAMES[path['edge']]}. "
               'Match the actor and requested action and keep stated conditions and proposal status.')
        original_count = measure(prefix)
        # Two comparisons see the same raw originals and linked excerpts.
        for count in (6, 4, 2):
            lane = [*priority, *(item for item in packet['ranks']['hybrid_graph'] if item not in pair_ids)][:count]
            context, picked, _ = reader_packet(prefix, lane, archive, measure)
            selected = {item['node'] for item in picked}
            if not pair_ids <= (visible | selected):
                continue
            fragments = viewer.packets(context)
            displayed = defaultdict(list)
            for part in fragments:
                displayed[part['node']].append(part['body'])
            if any(not any(' '.join(index[row['source']].text[slice(*row['evidence'])].split()) in body
                           for body in displayed[row['source']]) for row in ordered):
                continue
            raw = [*context, '\n\n'.join((cue, *raw_excerpt))]
            structured = [*context, '\n\n'.join((cue, *structure))]
            if max(measure(raw), measure(structured)) <= original_count + 1600:
                return (path, raw, structured, [item['node'] for item in picked])
    return None


def prepare(args, engine):
    prior = args.assets / LEDGER
    ledger, previous = read(prior / 'audit.json'), read(prior / 'protocol.json')
    assert ledger['complete'] == ledger['expected'] == 36 and ledger['response_replay'] == ledger['saved_receipts']
    for name, expected in ledger['sha256'].items():
        assert sha(prior / name) == expected
    spent = Decimal(ledger['cumulative_upper_cny'])
    assert spent + CAP <= TOTAL
    baseline, source = base(args.assets)
    current = args.assets / INDEX
    seal = read(current / 'seal.json')
    assert seal['baseline'] == sha(source) and seal['packs'] == sha(current / 'packs.json')
    graph = read(current / 'packs.json')
    assert graph.keys() == baseline.keys()
    excluded = set(read(args.assets / RESERVED)['cases']) | set(previous['cases'])
    missing = args.assets / 'groupmem-missing-relation-20261210'
    excluded |= set(read(missing / 'protocol.json')['cases'])
    excluded |= set(read(missing / 'never-correct-audit.json')['cases'])
    active = defaultdict(list)
    tasks, tags, packets, witness_pool = {}, {}, {}, {}
    measure = fast_tokenizer(args.assets)
    prompts, parser = pinned_prompts(args.dataset_dir)
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        resolver = ReviewSources(archive)
        aliases = PhaseRevisions(archive).membership
        for key, q in sorted(questions.items()):
            if key in excluded or q.category not in ROSTER:
                continue
            prefix = baseline[key]['evidence']
            visible = {row['node'] for row in resolver.packets(prefix)}
            proof = paired_context(q.query.partition(': ')[2], graph[key], prefix, archive, resolver, aliases, measure, visible)
            if proof is None:
                continue
            path, raw, structured, new_nodes = proof
            raw_used, structure_used = measure(raw) - measure(prefix), measure(structured) - measure(prefix)
            records = {name: {'context': context, 'extra_tokens': cost, 'new_nodes': nodes} for name, context, cost, nodes in (
                ('original', prefix, 0, []), ('linked_quotes', raw, raw_used, new_nodes),
                ('action_roles', structured, structure_used, new_nodes),
            )}
            active[q.category].append(key)
            packets[key], witness_pool[key] = records, path
            tasks[key] = {'question': q.query.partition(': ')[2], 'asking_user_id': q.asker, 'answer': q.answer}
            tags[key] = {'category': q.category, 'correct': baseline[key]['correct']}
        print(domain, sum(len(values) for values in active.values()), 'eligible proofs so far', flush=True)
    rng = Random(SEED)
    selected = [case for group in sorted(ROSTER) for case in rng.sample(sorted(active[group]), ROSTER[group])]
    rng.shuffle(selected)
    assert len(set(selected)) == sum(ROSTER.values())
    provider_path = args.assets / PROVIDER
    assert sha(provider_path) == previous['files']['provider'] and legacy_digest(prompts) == previous['prompts_sha256']
    provider = engine.load('action_reader_provider', provider_path)
    provider.CAP, provider.peak = int(CAP * engine.UNITS), lambda now: True
    assert provider.MODEL == MODEL
    engine.OUT, engine.ARM, engine.TOTAL, engine.CAP = args.output, ARMS, TOTAL, CAP
    witnesses = {key: witness_pool[key] for key in sorted(selected)}
    protocol = {'cases': selected, 'arms': ARMS, 'roster': ROSTER, 'seed': SEED, 'model': MODEL, 'dataset': REVISION,
                'eligible': {key: len(rows) for key,rows in active.items()}, 'prior_ledger': sha(prior/'audit.json'),
                'graph': sha(current/'packs.json'), 'prior_cny': str(spent), 'run_cap_cny': str(CAP),
                'project_cap_cny': str(TOTAL), 'prompts_sha256': legacy_digest(prompts),
                'files': {'provider': sha(provider_path), 'runner': sha(Path(__file__)), 'engine': sha(Path(engine.__file__))},
                'proof': digest(witnesses), 'packets': {key: digest(packets[key]) for key in selected}}
    write(args.output/'protocol.json', protocol)
    write(args.output/'witnesses.json', witnesses)
    print(f'Sealed {len(selected)} graph questions under CNY {CAP}.', flush=True)
    return (provider, prompts, parser, {key: tasks[key] for key in selected},
            {key: tags[key] for key in selected}, {key: packets[key] for key in selected}, protocol)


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
    sys.path.insert(0, str(args.assets/'groupmem-scoped-followup-20261208'))
    import paired as engine

    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output/'.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        prepared = prepare(args, engine)
        if args.mode == 'preflight':
            return 0
        if args.mode == 'live' and not engine.live(prepared, args.key_file, 6, len(prepared[-1]['cases'])):
            return 2
        return 0 if engine.audit(prepared) else 1


if __name__ == '__main__':
    raise SystemExit(main())
