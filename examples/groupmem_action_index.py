"""Index every message in the public archive before reading benchmark questions."""

import argparse
from collections import Counter
from dataclasses import dataclass
import gzip
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from examples.groupmem import CORPORA, verified
from examples.groupmem_action_graph import Action, extract
from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_evidence_routes_trial import read, sha, write


@dataclass(frozen=True)
class SourceParser:
    pipeline: object
    proof: dict


def load_parser():
    import spacy

    pipeline = spacy.load('en_core_web_sm', exclude=('ner',))
    if (spacy.__version__, pipeline.meta['version']) != ('3.8.11', '3.8.0'):
        raise ValueError('Expected spaCy 3.8.11 and en_core_web_sm 3.8.0')
    names = ('config.cfg', 'parser/model', 'tok2vec/model', 'tagger/model', 'attribute_ruler/patterns')
    return SourceParser(pipeline, {'spacy': spacy.__version__, 'model': pipeline.meta['version'],
                                   'files': {name: sha(pipeline.path / name) for name in names}})


def archive_for(dataset, domain):
    path = dataset / 'data' / 'final' / domain / f'synthetic_domain_channels_rolevariants_{domain}.json'
    return EpisodeIndex(json.loads(verified(path, CORPORA[domain][0])), declared=True)


def parse_row(row):
    return Action(row['source'], row['verb'], tuple(row['evidence']), tuple(row['predicate']),
                  tuple(map(tuple, row['actors'])), tuple(map(tuple, row['objects'])),
                  frozenset(row['actor_ids']), frozenset(row['theme']), row['status'], row['conditional'])


def archive_index(root, domain, helper):
    seal = read(root / f'{domain.lower()}-seal.json')
    path = root / f'{domain.lower()}.jsonl.gz'
    assert seal['sha256'] == sha(path) and seal['corpus'] == CORPORA[domain][0]
    assert seal['parser'] == helper.proof and seal['extractor'] == sha(Path(__file__).with_name('groupmem_action_graph.py'))
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        rows = [parse_row(row) for row in map(json.loads, stream)]
    assert len(rows) == seal['counts']['actions']
    return rows


def build(root, dataset, helper, domain):
    archive = archive_for(dataset, domain)
    sources = archive.transcript.by_node
    ordered = sorted(sources)
    output = root / f'{domain.lower()}.jsonl.gz'
    counts = Counter(messages=0, actions=0, covered=0)
    with NamedTemporaryFile(dir=root, prefix=f'{domain.lower()}-', delete=False) as temporary:
        with gzip.GzipFile(filename='', mode='wb', fileobj=temporary, mtime=0) as exact:
            for node, doc in zip(ordered, helper.pipeline.pipe((sources[key].text for key in ordered), batch_size=128), strict=True):
                message = sources[node]
                observations = list(extract(message, doc))
                for row in observations:
                    lo, hi = row.evidence
                    left, right = row.predicate
                    assert 0 <= lo <= left < right <= hi <= len(message.text)
                    assert all(lo <= a < b <= hi for a,b in (*row.actors, *row.objects))
                    exact.write((json.dumps(row.record(), ensure_ascii=False, sort_keys=True) + '\n').encode())
                    counts['actions'] += 1
                counts['messages'] += 1
                counts['covered'] += bool(observations)
                if counts['messages'] % 10000 == 0:
                    print(f"{domain}: indexed {counts['messages']}/{len(ordered)} messages", flush=True)
        Path(temporary.name).replace(output)
    assert counts['messages'] == len(sources)
    write(root / f'{domain.lower()}-seal.json', {'parser': helper.proof, 'corpus': CORPORA[domain][0],
                                                 'extractor': sha(Path(__file__).with_name('groupmem_action_graph.py')),
                                                 'counts': counts, 'sha256': sha(output), 'api_calls': 0})
    print(domain, dict(counts), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--dataset-dir', type=Path, required=True)
    cli.add_argument('--output', type=Path, required=True)
    cli.add_argument('--domains', nargs='+', choices=tuple(CORPORA), default=tuple(CORPORA))
    args = cli.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    helper = load_parser()
    for domain in args.domains:
        if (args.output / f'{domain.lower()}-seal.json').exists():
            archive_index(args.output, domain, helper)
        else:
            build(args.output, args.dataset_dir, helper, domain)


if __name__ == '__main__':
    main()
