"""Causal change detection over the four pinned GroupMemBench conversations."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from examples.benchmark_decision_semantics import Replay, append, completed, cost, exclusive, lines, metrics, read_data
from examples.groupmem import CORPORA, REVISION
from quotemem_team import decision_changes as changes, decision_semantics as ds
from quotemem_team.store import digest, encode


def prepare(root):
    batches, batch = [], []
    last = None
    for domain, channel, row in read_data(root):
        if (domain, channel) != last:
            history = changes.History()
            texts = {}
            last = domain, channel
        target = row["content"]
        if ds.SECRET.search(target) or not 0 < len(target) <= 4000:
            continue
        ref = domain + "/" + row["msg_node"]
        if changes.eligible(target):
            refs = history.search(target)
            if refs:
                batch.append((ref, refs, target, [texts[key] for key in refs]))
                if len(batch) == changes.BATCH:
                    batches.append(batch)
                    batch = []
        history.add(ref, target)
        texts[ref] = target
    if batch:
        batches.append(batch)
    return batches


def proposals(batches, done):
    jobs = {}
    for i, row in sorted(done.items()):
        if row["items"]:
            indices = {t: j for j, (t, _, _, _) in enumerate(batches[i])}
            jobs[i] = {indices[item["target"]]: item["spec"] for item in row["items"]}
    return jobs


def review_plan(directory, jobs, freeze=False):
    path = directory / "review-protocol.json"
    protocol = {"request": digest(changes.check_body([], {})), "proposals": digest(jobs)}
    if path.exists():
        if json.loads(path.read_text()) != protocol:
            raise ValueError("frozen review mismatch")
    elif (directory / "reviews.jsonl").exists():
        raise ValueError("missing review protocol")
    elif freeze:
        path.write_text(encode(protocol))


def evaluate(root, directory, batches):
    first = completed(directory / "predictions.jsonl", batches)
    jobs = proposals(batches, first)
    review_plan(directory, jobs)
    done = completed(directory / "reviews.jsonl", batches)
    targets = {r[0]: r[1] for batch in batches for r in batch}
    report = {"revision": REVISION, "model": ds.MODEL, "targets": len(targets), "batches": len(batches),
              "completed": len(first), "reviews": len(jobs), "reviewed": len(done),
              "complete": len(first) == len(batches) and jobs.keys() == done.keys(), "cost": cost(directory)}
    if not report["complete"]:
        return report

    # Join annotations after every prediction is frozen. Do not use reply_to,
    # phase, label, role, topic or linked IDs for search or model input.
    gold, links, past, adjacent, people, order = set(), {}, {}, set(), {}, {}
    previous = {}
    for domain, channel, row in read_data(root):
        ref = domain + "/" + row["msg_node"]
        session = (domain, channel)
        if ref in order:
            raise ValueError("duplicate message ID")
        if row["decision_type"] == "changed":
            gold.add(ref)
            linked = (row.get("decision_label") or {}).get("linked_to_msg")
            if linked:
                prior = domain + "/" + linked
                links[ref] = prior
                if order.get(prior) == session:
                    past[ref] = prior
                    if previous[session] == prior:
                        adjacent.add(ref)
        order[ref] = session
        people[ref] = row["author"]
        previous[session] = ref

    predicted, statuses = {}, {}
    initial = {item["target"]: item["prior"][item["spec"]["prior_index"]]
               for row in first.values() for item in row["items"]}
    for i, row in done.items():
        inputs = {ref: refs for ref, refs, _, _ in batches[i]}
        offered = {batches[i][j][0]: spec for j, spec in jobs[i].items()}
        for item in row["items"]:
            ref, refs, spec = item["target"], item["prior"], item["spec"]
            if inputs.pop(ref) != refs or type(spec["prior_index"]) is not int or not 0 <= spec["prior_index"] < len(refs):
                raise ValueError("mismatched history")
            predicted[ref] = refs[spec["prior_index"]]
            if predicted[ref] != initial[ref] or any(spec[k] != offered[ref][k] for k in ("before", "decision")):
                raise ValueError("review changed source")
            statuses[ref] = spec["status"]

    def score(scope):
        causal = set(past) & scope
        selected = set(predicted) & scope
        exact = {r for r in selected & causal if predicted[r] == past[r]}
        cross = {r for r in causal if people[r] != people[past[r]]}
        return {"messages": len(scope), "linked": len(set(links) & scope), "causal": len(causal),
                "adjacent": len(adjacent & scope), "routed_causal": len(set(targets) & causal),
                "retrieved_first": sum(past[r] in targets.get(r, [])[:1] for r in causal),
                "retrieved_top_k": sum(past[r] in targets.get(r, []) for r in causal),
                "initial": metrics(set(initial) & scope, gold & scope),
                "initial_exact": sum(initial.get(r) == past[r] for r in causal),
                "selected": metrics(selected, gold & scope), "selected_causal": len(selected & causal),
                "exact_pairs": len(exact), "exact_cross_speaker": len(exact & cross), "cross_speaker": len(cross),
                "statuses": dict(Counter(statuses[r] for r in selected)),
                "exact_statuses": dict(Counter(statuses[r] for r in exact))}

    report["all"] = score(set(order))
    report["domains"] = {domain: score({r for r in order if r.startswith(domain + "/")}) for domain in CORPORA}
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("dataset", type=Path)
    cli.add_argument("directory", type=Path)
    cli.add_argument("--key-file", type=Path)
    cli.add_argument("--cap-cny", type=float, default=0)
    cli.add_argument("--workers", type=int, choices=range(1, 17), default=4)
    cli.add_argument("--limit", type=int)
    cli.add_argument("--review", action="store_true")
    args = cli.parse_args()
    with exclusive(args.directory):
        batches = prepare(args.dataset)
        protocol = {"dataset": REVISION, "model": ds.MODEL, "endpoint": ds.BASE, "batch": changes.BATCH,
                    "top": changes.TOP, "history": changes.HISTORY, "batches": digest(batches),
                    "request": digest(changes.request_body([("target", ["prior"])]))}
        path = args.directory / "protocol.json"
        if path.exists() and json.loads(path.read_text()) != protocol:
            raise ValueError("frozen protocol mismatch")
        path.write_text(encode(protocol))
        if args.key_file:
            if not 0 < args.cap_cny <= 100:
                cli.error("Supply an explicit positive budget up to CNY 100.")
            token = args.key_file.read_text().splitlines()[0].strip()
            runner = Replay(args.directory, token, args.cap_cny)
            done = completed(runner.results, batches)

            def compare(i):
                batch = batches[i]
                windows = [(t, priors) for _, _, t, priors in batch]
                runner.request(i, batch, changes.request_body(windows), "compare",
                               lambda reply: changes.decode(reply, windows))

            todo = [i for i in range(len(batches)) if i not in done][:args.limit]
            with ThreadPoolExecutor(args.workers) as pool:
                list(pool.map(compare, todo))
                done = completed(runner.results, batches)
                if args.review and len(done) == len(batches):
                    jobs = proposals(batches, done)
                    review_plan(args.directory, jobs, freeze=True)
                    reviewed = completed(args.directory / "reviews.jsonl", batches)
                    failures = Counter(r["batch"] for r in lines(runner.path) if r.get("status") == "invalid_response")

                    def verify(i):
                        windows = [(t, priors) for _, _, t, priors in batches[i]]

                        def request(group, split=False):
                            return runner.request(i, batches[i], changes.check_body(windows, group), "review",
                                                  lambda reply: changes.checked(reply, windows, group), partial=split)

                        if failures[i] < 3 or len(jobs[i]) == 1:
                            request(jobs[i])
                            return
                        parts = [request({j: spec}, True) for j, spec in jobs[i].items()]
                        if all(parts):
                            with runner.lock:
                                append(args.directory / "reviews.jsonl",
                                       {"batch": i, "digest": digest(batches[i]), "split": len(parts),
                                        "emitted": sum(r["emitted"] for r in parts),
                                        "items": [item for r in parts for item in r["items"]]})

                    list(pool.map(verify, [i for i in jobs if i not in reviewed][:args.limit]))
        report = evaluate(args.dataset, args.directory, batches)
        (args.directory / "report.json").write_text(json.dumps(report, indent=2))
        print(encode(report))


if __name__ == "__main__":
    main()
