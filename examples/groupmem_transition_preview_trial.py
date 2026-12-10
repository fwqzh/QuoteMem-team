"""Expose the changed action in a preview while keeping its source and budget."""

import argparse
from collections import Counter, defaultdict
from functools import lru_cache
import json
from pathlib import Path
import re
import sys

from examples.groupmem import CORPORA
from examples.groupmem_contrastive_previews_trial import KEEP, PREVIEWS, original_preview, preview_meter
from examples.groupmem_evidence_routes_trial import domain_config, read, sha, write
from examples.groupmem_phase_revisions import EARLIER
from examples.groupmem_revision_documents import replacement_document
from examples.groupmem_source_previews import Preview
from examples.groupmem_source_spans import SourceSpan, spans
from examples.groupmem_updates import update_query


PRIOR = re.compile(r'\b(?:original|previous|earlier|old|prior)\s+(?:\w+\s+){0,3}'
                   r'(?:plan|decision|rule|standard|assumption|policy|freeze|contract)\b', re.I)
ACTION = re.compile(r'^[\s*#>\-]*(?:propos(?:e|al)|recommend|instead|let[’\']s|'
                    r'(?:we|i) (?:should|will|would)|shift|move|switch|replace|release|'
                    r'pause|defer|freeze|delay|keep|require|start|use|add|run|lock)\b', re.I)


def transition(message):
    document = replacement_document(message, discourse=True)
    if document is not None:
        return document.replacement
    earlier = PRIOR.search(message.text)
    if earlier is not None:
        return next((item for item in spans(message)
                     if item.start >= earlier.end() and ACTION.search(item.quote)), None)
    return None


def compact(archive, entries, question, count, ceiling, resolve):
    """Change only byte-for-byte body slices in unprotected current-state previews."""
    source = [original_preview(archive, entry) for entry in entries]
    if not update_query(question) or EARLIER.search(question):
        return entries
    rendered = [preview.render() for preview in source]
    assert count('\n'.join(rendered)) <= ceiling
    result = list(entries)
    for index, old in enumerate(source[KEEP:], KEEP):
        candidate = resolve(old.quote.message.node)
        if candidate is None or old.quote.end > candidate.start:
            continue
        ends = [candidate.end, *(candidate.start + m.start() for m in re.finditer(r'\s+', candidate.quote))]
        for end in sorted(set(ends), reverse=True):
            if end - candidate.start < 24:
                break
            revised = Preview(SourceSpan(candidate.message, candidate.start, end), old.phase).render()
            trial = [*rendered[:index], revised, *rendered[index+1:]]
            if count('\n'.join(trial)) <= ceiling:
                result[index] = {'id': old.node, 'start': candidate.start, 'end': end}
                rendered = trial
                break
    return result


def run(args):
    source = args.output / 'previews.json'
    proof = read(args.output / 'previews-seal.json')
    pinned = args.assets / PREVIEWS
    assert sha(source) == proof['preview_sets'] and sha(pinned) == proof['original']
    original = {row['case']: row for row in map(json.loads, pinned.open())}
    cases = read(source)
    meter = preview_meter(args.assets)
    variants = {}
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)

        @lru_cache(maxsize=None)
        def resolve(node):
            return transition(archive.transcript.by_node[node])

        for key in sorted(cases.keys() & questions.keys()):
            question = questions[key].query.partition(': ')[2]
            variants[key] = {arm: compact(archive, cases[key][arm], question, meter, original[key]['tokens'], resolve)
                             for arm in ('control', 'phase_lineage')}
    assert variants.keys() == cases.keys()
    variant_path = args.output / 'transition-previews.json'
    write(variant_path, variants)
    write(args.output / 'transition-seal.json', {'previews': sha(source), 'variant': sha(variant_path),
                                                 'code': sha(Path(__file__)), 'api_calls': 0})


def audit(args):
    from measure import contains, literal_evidence

    root = args.output
    variants = root / 'transition-previews.json'
    seal = read(root / 'transition-seal.json')
    assert seal['variant'] == sha(variants) and seal['previews'] == sha(root / 'previews.json')
    initial, altered = read(root / 'previews.json'), read(variants)
    original = {row['case']: row for row in map(json.loads, (args.assets / PREVIEWS).open())}
    groups, cases = defaultdict(lambda: defaultdict(Counter)), {}
    before = read(root / 'preview-audit.json')['cases']
    measure = preview_meter(args.assets)
    for domain in CORPORA:
        archive, questions = domain_config(args.dataset_dir, domain)
        keys = initial.keys() & questions.keys()
        fields = {key: (domain, {'answer': questions[key].answer, 'question': questions[key].query.partition(': ')[2]})
                  for key in keys}
        refs = literal_evidence(archive, keys, fields)
        for key in sorted(keys):
            cases[key] = {}
            for arm, deck in altered[key].items():
                old = initial[key][arm]
                assert [item['id'] for item in old] == [item['id'] for item in deck] and old[:KEEP] == deck[:KEEP]
                previews = [original_preview(archive, item) for item in deck]
                assert measure('\n'.join(item.render() for item in previews)) <= original[key]['tokens']
                old_hit = before[key]['arms'][arm]['shown']
                shown = [p.node for p in previews if contains((p.quote.quote,), refs[key])]
                changed = sum(a != b for a, b in zip(old, deck, strict=True))
                cases[key][arm] = {'original_shown': old_hit, 'shown_ids': shown, 'changed': changed}
                groups[before[key]['cohort']][arm].update(total=1, before=old_hit, after=bool(shown),
                                                          changed=changed > 0, gained=bool(shown) and not old_hit,
                                                          lost=old_hit and not shown)
    assert cases.keys() == initial.keys()
    write(root / 'transition-audit.json', {'seal': sha(root / 'transition-seal.json'), 'groups': groups,
                                           'cases': cases, 'api_calls': 0})
    print(json.dumps(groups, indent=2))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode', choices=('rank', 'audit'))
    for option in ('assets', 'dataset-dir', 'output'):
        cli.add_argument(f'--{option}', required=True, type=Path)
    args = cli.parse_args()
    sys.path.insert(0, str(args.assets.resolve() / 'groupmem-selection-fusion-20261208'))
    (run if args.mode == 'rank' else audit)(args)


if __name__ == '__main__':
    main()
