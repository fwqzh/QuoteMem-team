"""Freeze, run, and audit a matched comparison of deeper initial retrieval."""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import fcntl
import json
from pathlib import Path
from random import Random
import sys

from examples.groupmem import CORPORA, REVISION
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_depth_selection import (
    DEPTHS, MAX_EXCERPT, READER_EXPANSION, SELECTOR, Candidate, excerpt, pack, parse_selection, request,
)
from examples.groupmem_phrase_paths_trial import freeze, read, sha, tasks_for, transcript
from examples.groupmem_relation_index_trial import counter
from examples.groupmem_source_spans import SourceSpan
from quotemem_team.store import digest


BASE_ARM = "fresh_baseline"
ARMS = (BASE_ARM, *DEPTHS)
SAMPLE = {"multi_hop": 16, "knowledge_update": 16, "temporal": 8, "term_ambiguity": 8,
          "user_implicit": 8, "abstention": 8}
SEED = 12101948
RUN_CAP = Decimal("15.5")
PROJECT_LIMIT = Decimal("650")


def baseline_from(assets):
    prior = assets / "groupmem-minilm-full-20261210/full"
    path = prior / "pairs.jsonl"
    assert sha(path) == read(prior / "audit.json")["file_hashes"]["pairs.jsonl"]
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    baseline = {row["case"]: row for row in rows}
    assert len(baseline) == len(rows) == 715
    return baseline


def depth_sources(assets):
    parent = assets / "groupmem-contextual-index-20261207"
    return {name: parent / f"{name.lower()}-dense-ranks.json" for name in CORPORA}


def prepare(assets, output, baseline):
    ranks = depth_sources(assets)
    registry = {domain: read(path) for domain, path in ranks.items()}
    reserve = assets / "groupmem-candidate-choice-20261206/fresh/frozen-cohort.json"
    older = assets / "groupmem-local-evidence-20261210/answer/paired/protocol.json"
    excluded = set(read(reserve)["cases"]) | set(read(older)["cases"])
    possible = defaultdict(list)
    for case in sorted(set().union(*(bank.keys() for bank in registry.values())) - excluded):
        possible[baseline[case]["category"]].append(case)
    rng = Random(SEED)
    roster = [case for kind, n in SAMPLE.items() for case in rng.sample(possible[kind], n)]
    rng.shuffle(roster)

    diagnostic = assets / "groupmem-relation-index-20261210/stage-diagnostic.json"
    assert read(diagnostic)["full_run_sha256"] == read(assets / "groupmem-minilm-full-20261210/full/audit.json")[
        "file_hashes"]["pairs.jsonl"]
    flagged = {case for case, stage in read(diagnostic)["cases"].items() if stage == "outside_preview"}
    freeze(output / "roster.json", {
        "model": "deepseek-v4-flash-0731", "dataset_commit": REVISION, "seed": SEED, "cases": roster,
        "diagnostic": sorted(flagged), "excluded": sorted(excluded), "arms": list(ARMS), "depths": DEPTHS,
        "caps": {"new_reader_tokens": READER_EXPANSION, "cny": str(RUN_CAP)},
        "inputs": {str(path): sha(path) for path in (
            Path(__file__), Path("examples/groupmem_depth_selection.py"), reserve, older, diagnostic, *ranks.values())},
        "answer_model_policy": "fresh answer and judge for each distinct reader context",
        "selection_inputs": "question, frozen reader evidence and canonical source excerpts",
    })
    considered = set(roster) | flagged
    outputs = {}
    for domain, bank in registry.items():
        archive = transcript(domain)
        index = archive.transcript
        resolver = ReviewSources(archive)
        questions = {case: item["question"] for case, (_, item) in tasks_for(domain).items()}
        packets = {}
        for case in sorted(considered & bank.keys()):
            row = baseline[case]
            seen = {source["node"] for source in resolver.packets(row["evidence"])} | set(row["opened"])
            nodes = bank[case]["contextual_hybrid"]
            assert len(set(nodes)) == len(nodes) == 240
            items = {}
            for rank, node in enumerate(nodes, 1):
                if node in seen:
                    continue
                segment = excerpt(index.by_node[node], questions[case], index.term_weights)
                items[rank] = Candidate(node, segment.start, segment.end)
            packets[case] = {arm: [item for rank, item in items.items() if rank <= depth] for arm, depth in DEPTHS.items()}
            n = len(packets[case]["first_100"])
            assert packets[case]["first_240"][:n] == packets[case]["first_100"]
        path = output / f"{domain.lower()}-decks.json"
        freeze(path, packets)
        outputs[path.name] = sha(path)
        print(f"Sealed {len(packets)} {domain} ranked decks.", flush=True)
    freeze(output / "decks.json", outputs)


def load_decks(output, baseline):
    spec = read(output / "roster.json")
    assert all(sha(Path(path)) == fingerprint for path, fingerprint in spec["inputs"].items())
    decks = {}
    archive, questions = {}, {}
    for name, fingerprint in read(output / "decks.json").items():
        path = output / name
        assert sha(path) == fingerprint
        domain = name.split("-")[0].title()
        current = transcript(domain)
        archive[domain.lower()] = current
        items = tasks_for(domain)
        domain_decks = read(path)
        questions.update({case: items[case][1] for case in domain_decks})
        for case, arms in domain_decks.items():
            known = set(baseline[case]["opened"]) | set(baseline[case]["supplement"])
            for arm, sources in arms.items():
                assert len(sources) <= DEPTHS[arm]
                assert len({node for node, _, _ in sources}) == len(sources)
                for node, left, right in sources:
                    assert node not in known and 0 <= left < right <= len(current.transcript.by_node[node].text)
                    assert right - left <= MAX_EXCERPT
            decks[case] = arms
    assert set(spec["cases"]) <= decks.keys()
    return spec, archive, questions, decks


def diagnose(assets, output, baseline, spec, archive, decks):
    from measure import contains, literal_evidence

    stage = set(spec["diagnostic"])
    result = Counter()
    for domain in sorted(CORPORA):
        source = archive[domain.lower()]
        tasks = tasks_for(domain)
        cases = stage & tasks.keys() & decks.keys()
        clues = literal_evidence(source, cases, tasks)
        for case, phrases in clues.items():
            assert phrases and not contains(baseline[case]["evidence"], phrases)
            result["n"] += 1
            ids = set().union(*phrases.values())
            for arm, rows in decks[case].items():
                result[arm + "_original"] += bool(ids.intersection(node for node, _, _ in rows))
                result[arm + "_shown"] += contains(
                    [SourceSpan(source.transcript.by_node[node], start, end).quote for node, start, end in rows], phrases
                )
    freeze(output / "diagnostic.json", result)
    print(json.dumps(result, sort_keys=True), flush=True)


def reader(assets, output, baseline, spec, archive, questions, decks):
    import paired as engine

    engine.OUT, engine.ARM, engine.CAP, engine.TOTAL = output / "paired", ARMS, RUN_CAP, PROJECT_LIMIT
    engine.OUT.mkdir(exist_ok=True)
    provider = engine.load("depth_selector_provider", assets / "groupmem-v4-flash-0731-20261203/run.py")
    provider.CAP = int(RUN_CAP * engine.UNITS)
    provider.peak = lambda now: True
    grader = engine.load("depth_selector_grader", assets / "groupmem-update-trails-20261204/paid.py")
    prompts, parser = grader.prompts_and_parser()
    compare = engine.load("depth_selector_old_protocol", assets / "groupmem-preview-full-812b83c-20261205/run.py")
    anchor = assets / "groupmem-minilm-full-20261210/full"
    assert provider.MODEL == spec["model"]
    assert compare.digest(prompts) == read(anchor / "protocol.json")["prompts_sha256"]
    ledger = anchor / "audit.json"
    spent = Decimal(read(ledger)["cumulative_upper_cny"])
    assert spent + RUN_CAP <= PROJECT_LIMIT
    original_evaluate = engine.evaluate
    used = {case: decks[case] for case in spec["cases"]}
    measure = counter(assets)
    protocol = {**spec, "prior_cny": str(spent), "ledger_sha256": sha(ledger),
                "decks_sha256": sha(output / "decks.json"), "selector_sha256": digest(SELECTOR),
                "prompt_sha256": compare.digest(prompts), "cap_cny": str(RUN_CAP)}
    engine.freeze(engine.OUT / "protocol.json", protocol)

    def evaluate(case, prompts, parser, item, base, case_decks, call):
        context = base["evidence"]
        prefix = {"context": context, "new_nodes": [], "extra_tokens": 0}
        evidence = {BASE_ARM: prefix}
        logged = {}
        index = archive[case.split("/")[0]].transcript
        for arm in DEPTHS if int(digest(case)[0], 16) % 2 else reversed(DEPTHS):
            candidates = case_decks[arm]
            user = request(item["question"], item["asking_user_id"], context, candidates, index)
            answer, stop = call(case, "select_" + arm, SELECTOR, user, False, 1024)
            picked = parse_selection(answer, len(candidates))
            if picked is None or stop == "length":
                answer, stop = call(case, "select_" + arm + "_retry", SELECTOR,
                                    user + "\nReturn a single JSON object only.", False, 1536)
                picked = parse_selection(answer, len(candidates))
            if picked is None or stop == "length":
                raise ValueError(f"Unusable source selection for {arm}")
            chosen = pack(context, candidates, picked, index, measure)
            evidence[arm] = chosen
            logged[arm] = {"picked": picked, "opened": chosen["new_nodes"],
                           "selector_tokens": measure([SELECTOR, user]), "candidates": len(candidates)}
        result = original_evaluate(case, prompts, parser, item, base, evidence, call)
        result["sources"] = {arm: {**data, "picked": list(data["picked"])} for arm, data in logged.items()}
        return result

    engine.evaluate = evaluate
    preparation = provider, prompts, parser, {case: questions[case] for case in used}, baseline, used, protocol
    return engine, preparation


def preflight(assets, baseline, spec, archive, questions, decks):
    measure = counter(assets)
    sizes = Counter()
    for case in spec["cases"]:
        question = questions[case]
        context = baseline[case]["evidence"]
        index = archive[case.split("/")[0]].transcript
        for arm, records in decks[case].items():
            sizes[arm] += measure([SELECTOR, request(question["question"], question["asking_user_id"],
                                                    context, records, index)])
        sizes["old_reader"] += measure(context)
    lean_cost = (sum(sizes[arm] for arm in DEPTHS) + 3 * sizes["old_reader"] + 9000 * len(spec["cases"])) * .000003
    print(json.dumps({"cases": len(spec["cases"]), "input_tokens": sizes,
                      "input_cny_at_peak_with_reader_headroom": round(lean_cost, 3)}, sort_keys=True), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("prepare", "preflight", "live", "audit"))
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--key-file", type=Path)
    cli.add_argument("--workers", type=int, default=16, choices=range(1, 25))
    args = cli.parse_args()
    if args.stage == "live" and not args.key_file:
        cli.error("live mode requires a key file")
    assets, output = args.assets.resolve(), args.output.resolve()
    sys.path.insert(0, str(assets / "groupmem-selection-fusion-20261208"))
    sys.path.insert(0, str(assets / "groupmem-scoped-followup-20261208"))
    baseline = baseline_from(assets)
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.stage == "prepare":
            prepare(assets, output, baseline)
        else:
            spec, archive, questions, decks = load_decks(output, baseline)
            if args.stage == "preflight":
                diagnose(assets, output, baseline, spec, archive, decks)
                preflight(assets, baseline, spec, archive, questions, decks)
            else:
                engine, setup = reader(assets, output, baseline, spec, archive, questions, decks)
                if args.stage == "live" and not engine.live(setup, args.key_file, args.workers, len(spec["cases"])):
                    return 2
                assert engine.audit(setup)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
