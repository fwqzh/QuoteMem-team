"""Compare local reranking and verbatim evidence on identical full-topic banks."""

import argparse
from dataclasses import asdict
from hashlib import sha1
from importlib.metadata import version
from itertools import zip_longest
import json
from math import isfinite
from pathlib import Path
import sys
from time import perf_counter

from examples.groupmem_local_evidence import LocalHighlight, LocalRelevance
from examples.groupmem_topic_time_trial import read, unique


CHECKPOINTS = {
    "gte": ("Alibaba-NLP/gte-reranker-modernbert-base", "f7481e6055501a30fb19d090657df9ec1f79ab2c",
            "onnx/model_int8.onnx", "ecc6a0ae67cee3d898167802383112d9185ca9250e07bd5d1fa65019b050179d"),
    "verbatim": ("KRLabsOrg/verbatim-rag-modern-bert-v2", "6a967332efedfe5aca9b85b8310cc68d9ac6f881",
                 "model.safetensors", "3127f7ead12786b4ab740191105d8a8e0febe6f8109e479ea0c1e9238fd79398"),
}
MAXIMUM = 100
CUTOFF = 36


def score_mode(model, mode, question, originals):
    rendered = [source.render() for source in originals]
    if mode == "gte":
        return model.score(question, rendered), {}

    selected = {}
    scores = []
    for source, rendered_text, hits in zip(originals, rendered, model.score(question, rendered), strict=True):
        body_start = rendered_text.index("\n") + 1
        verified = []
        for span in hits:
            assert 0 <= span.start < span.end <= len(rendered_text)
            if span.end <= body_start:
                continue
            start, end = max(span.start, body_start) - body_start, span.end - body_start
            assert 0 <= start < end <= len(source.text)
            raw = asdict(span)
            raw.update(start=start, end=end)
            verified.append(raw)
        if verified:
            selected[source.node] = verified
        scores.append(max((span["score"] for span in verified), default=0))
    return scores, selected


def replay(assets, output, mode):
    from compare import CORPORA, EpisodeIndex, literal_evidence, pair_metrics, sha, tasks_for, verified, write
    from measure import contains
    from paired import freeze

    baseline = assets / "groupmem-topic-time-20261210"
    reference = read(baseline / "rerank-audit.json")
    assert sha(baseline / "rerank-protocol.json") == reference["protocol_sha256"]
    depth = read(baseline / "depth-audit.json")
    cases = set(depth["results"])
    assert len(cases) == depth["n"] == reference["count"] == 68
    repo, revision, weights, expected = CHECKPOINTS[mode]
    checkpoint = output / mode
    assert sha(checkpoint / weights) == expected
    tokenizer_bytes = (checkpoint / "tokenizer.json").read_bytes()
    assert sha1(f"blob {len(tokenizer_bytes)}\0".encode() + tokenizer_bytes).hexdigest() == (
        "f418c5fa0465aa7f506bf17c4533239f162ab8e9"
    )
    model = LocalRelevance(checkpoint) if mode == "gte" else LocalHighlight(checkpoint)
    protocol = {
        "model": repo, "revision": revision, "checkpoint": expected, "mode": mode, "api_calls": 0,
        "dependency": version("onnxruntime" if mode == "gte" else "transformers"),
        "cases": sorted(cases), "bank_size": MAXIMUM, "cutoff": CUTOFF,
        "input_banks": {name: sha(baseline / f"{name.lower()}-depth-ranks.json") for name in CORPORA},
        "code": sha(Path(__file__)), "scoring": sha(Path("examples/groupmem_local_evidence.py")),
        "gate": "at least five net additional evidence matches versus MiniLM interleaving at rank 36",
        "candidate_choice": "retrospective prior misses with an unseen source containing a searchable phrase",
    }
    target = output / f"{mode}-results"
    target.mkdir(exist_ok=True)
    freeze(target / "protocol.json", protocol)
    scored = {}
    for domain, (source_hash, _) in sorted(CORPORA.items()):
        start = perf_counter()
        tasks = tasks_for(domain)
        chosen = sorted(tasks.keys() & cases)
        raw = Path("groupmem-source/data/final") / domain / f"synthetic_domain_channels_rolevariants_{domain}.json"
        archive = EpisodeIndex(json.loads(verified(raw, source_hash)), declared=True)
        originals = archive.transcript.by_node
        banks = read(baseline / f"{domain.lower()}-depth-ranks.json")
        comparator = baseline / f"{domain.lower()}-rerank-scores.json"
        assert sha(comparator) == reference["score_files"][domain]
        minilm = read(comparator)
        case_paths = {}
        for index, case in enumerate(chosen, 1):
            path = target / (case.replace("/", "-") + ".json")
            bank = banks[case]["plain"][:MAXIMUM]
            assert minilm[case]["dense"] == bank[:CUTOFF]
            if not path.exists():
                margins, support = score_mode(model, mode, tasks[case][1]["question"], [originals[node] for node in bank])
                assert len(margins) == len(bank) == MAXIMUM and all(isfinite(score) for score in margins)
                ranked = [node for _, node in sorted(zip(margins, bank, strict=True), key=lambda pair: -pair[0])]
                mixed = unique([node for pair in zip_longest(bank, ranked) for node in pair], count=CUTOFF)
                freeze(path, {"scores": margins, "support": support, "ranking": ranked[:CUTOFF], "mixed": mixed})
            case_paths[case] = path
            if index % 5 == 0 or index == len(chosen):
                print(f"{mode} {domain} {index}/{len(chosen)} banks in {perf_counter()-start:.1f}s.", flush=True)
        refs = literal_evidence(archive, chosen, tasks)
        for case, path in case_paths.items():
            row = read(path)
            ids = set().union(*refs[case].values())
            selections = {"dense": minilm[case]["dense"], "minilm": minilm[case]["mixed"],
                          "new": row["ranking"], "new_mixed": row["mixed"]}
            group = {label: bool(ids & set(nodes)) for label, nodes in selections.items()}
            if mode == "verbatim":
                delivered = [originals[node].text[span["start"]:span["end"]] for node in row["mixed"]
                             for span in row["support"].get(node, ())]
                group["displayed_exact_excerpts"] = contains(delivered, refs[case])
            scored[case] = group
    assert scored.keys() == cases
    summary = {label: sum(row[label] for row in scored.values()) for label in next(iter(scored.values()))}
    assert summary["dense"] == reference["dense"] and summary["minilm"] == reference["mixed"]
    result = {
        "n": len(cases), "mode": mode, "coverage": summary, "api_calls": 0,
        "mixed_vs_minilm": pair_metrics([(row["minilm"], row["new_mixed"]) for row in scored.values()]),
        "mixed_vs_dense": pair_metrics([(row["dense"], row["new_mixed"]) for row in scored.values()]),
        "protocol_sha256": sha(target / "protocol.json"), "cases": scored,
    }
    write(target / "audit.json", result)
    print(summary, result["mixed_vs_minilm"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", choices=CHECKPOINTS, required=True)
    args = parser.parse_args()
    assets, output = args.assets.resolve(), args.output.resolve()
    sys.path.insert(0, str(assets / "groupmem-scoped-followup-20261208"))
    replay(assets, output, args.model)


if __name__ == "__main__":
    main()
