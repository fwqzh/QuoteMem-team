"""Offline or explicitly budgeted replay of GroupMemBench conversation decisions.

Only verified conversation files are read. Labels are joined after predictions.
The ledger reserves peak DashScope Beijing rates (CNY 3/9 per million) without
cache or free-tier discounts. No questions, answer model or judge is involved.
"""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import threading
import time
from urllib.error import HTTPError

from examples.groupmem import CORPORA, REVISION, verified
from quotemem_team import decision_semantics as ds
from quotemem_team.decision_cues import extract_import
from quotemem_team.store import digest, encode


def read_data(root):
    for domain, (blob, _) in sorted(CORPORA.items()):
        path = root / "data" / "final" / domain / f"synthetic_domain_channels_rolevariants_{domain}.json"
        for channel, messages in sorted(json.loads(verified(path, blob)).items()):
            ordered = sorted(messages, key=lambda m: (m["timestamp"], m["msg_node"]))
            for row in ordered:
                yield domain, channel, row


def prepare(root):
    batches, pending, rules = [], [], set()
    previous = None
    for domain, channel, row in read_data(root):
        target = row["content"]
        ref = domain + "/" + row["msg_node"]
        prior = previous
        previous = (domain, channel, row["author"], ref, target)
        if extract_import(target):
            rules.add(ref)
            continue
        if not ds.eligible(target):
            continue
        if (not prior or prior[:2] != (domain, channel) or not prior[2] or not row["author"] or prior[2] == row["author"]
                or len(prior[4]) > 4000 or ds.SECRET.search(prior[4])):
            prior = None
        pending.append((ref, prior[3] if prior else None, target, prior[4] if prior else None))
        if len(pending) == ds.BATCH:
            batches.append(pending)
            pending = []
    if pending:
        batches.append(pending)
    return batches, rules


def lines(path):
    return [json.loads(s) for s in path.read_text().splitlines()] if path.exists() else []


def append(path, record):
    with path.open("a") as out:
        out.write(encode(record) + "\n")
        out.flush()
        os.fsync(out.fileno())


def cost(directory):
    outstanding, counter = {}, Counter()
    for row in lines(directory / "ledger.jsonl"):
        if "reserve" in row:
            outstanding[row["id"]] = row["reserve"]
            counter["calls"] += 1
        else:
            limit = outstanding.pop(row["id"])
            if row["charge"] > limit:
                raise ValueError("charge exceeds reservation")
            counter.update(charged=row["charge"], prompt=row["prompt"], completion=row["completion"],
                           uncertain=int(row["uncertain"]))
    return {**counter, "reserved": sum(outstanding.values()),
            "upper_cny": (counter["charged"] + sum(outstanding.values())) / 1_000_000}


@contextmanager
def exclusive(directory):
    import fcntl

    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (directory / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class Replay:
    def __init__(self, directory, token, cap):
        self.provider = ds.DecisionModel(ds.BASE, ds.MODEL, token)
        self.path = directory / "ledger.jsonl"
        self.results = directory / "predictions.jsonl"
        self.lock = threading.Lock()
        prior = cost(directory)
        self.next = prior.get("calls", 0)
        self.remaining = int(cap * 1_000_000) - prior.get("charged", 0) - prior["reserved"]
        self.halted = False

    def call(self, index, batch, specs=None, *, partial=False):
        windows = [(row[2], row[3]) for row in batch]
        review = specs is not None
        body = ds.review_body(windows, specs) if review else ds.request_body(windows)
        stage = "review" if review else "extract"
        def parse(response):
            return ds.review_decode(response, specs) if review else ds.decode(response, windows)

        return self.request(index, batch, body, stage, parse, partial=partial)

    def request(self, index, batch, body, stage, parse, *, partial=False):
        review = stage == "review"
        reserve = 3 * (len(encode(body).encode()) + 2048) + 9 * body["max_tokens"]
        for attempt in range(3):
            with self.lock:
                if self.halted or reserve > self.remaining:
                    return
                self.remaining -= reserve
                self.next += 1
                n = self.next
                append(self.path, {"id": n, "stage": stage, "batch": index, "reserve": reserve})
            status, prompt, output, response = "network", 0, 0, None
            charge, uncertain, accepted = reserve, True, None
            try:
                response = self.provider.complete(body)
                status = "invalid_response"
                usage = response["usage"]
                prompt, output = usage["prompt_tokens"], usage["completion_tokens"]
                if type(prompt) is not int or type(output) is not int or prompt < 1 or output < 0:
                    raise ValueError
                charge, uncertain = prompt * 3 + output * 9, False
                accepted = parse(response)
                status = "ok"
            except HTTPError as error:
                status = "HTTP_" + str(error.code)
                error.close()
                if error.code < 500:
                    charge, uncertain = 0, False
                    if error.code not in (408, 429):
                        self.halted = True
            except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
                pass
            finally:
                with self.lock:
                    self.remaining += reserve - charge
                    append(self.path, {"id": n, "batch": index, "status": status, "charge": charge,
                                       "prompt": prompt, "completion": output, "uncertain": uncertain})
                    if charge > reserve:
                        self.halted = True
                        raise ValueError("reservation exceeded")
                    if accepted is not None:
                        items = [{"target": batch[i][0], "prior": batch[i][1], "spec": spec}
                                 for i, spec in accepted.items()]
                        raw = json.loads(response["choices"][0]["message"]["content"])["keep" if review else "items"]
                        result = {"batch": index, "digest": digest(batch), "emitted": len(raw), "items": items}
                        if not partial:
                            append(self.results.with_name("reviews.jsonl") if review else self.results, result)
            if accepted is not None or self.halted:
                return result if accepted is not None else None
            time.sleep(2 ** attempt)
        print(f"Batch {index} incomplete ({status})", flush=True)

    def split(self, index, batch):
        mid = len(batch) // 2
        parts = [self.call(index, part, partial=True) for part in (batch[:mid], batch[mid:])]
        if all(parts):
            with self.lock:
                append(self.results, {"batch": index, "digest": digest(batch), "split": mid,
                                      "emitted": sum(r["emitted"] for r in parts),
                                      "items": parts[0]["items"] + parts[1]["items"]})


def metrics(selected, positive):
    tp = len(selected & positive)
    return {"selected": len(selected), "hits": tp, "positives": len(positive),
            "precision": tp / len(selected) if selected else 0, "recall": tp / len(positive) if positive else 0}


def completed(path, batches):
    done = {}
    for row in lines(path):
        i = row["batch"]
        if type(i) is not int or not 0 <= i < len(batches) or i in done or row["digest"] != digest(batches[i]):
            raise ValueError("batch mismatch")
        done[i] = row
    return done


def screening(batches, done):
    jobs = {}
    for i, row in sorted(done.items()):
        windows = [(t, p) for _, _, t, p in batches[i]]
        positions = {(ref, prior): j for j, (ref, prior, _, _) in enumerate(batches[i])}
        found = {positions[(item["target"], item["prior"])]: item["spec"] for item in row["items"]}
        if specs := ds.screen(windows, found):
            jobs[i] = specs
    return jobs


def review_protocol(directory, jobs, *, freeze=False):
    path = directory / "review-protocol.json"
    expected = {"prompt": digest(ds.review_body([], {})), "proposals": digest(jobs)}
    if path.exists():
        if json.loads(path.read_text()) != expected:
            raise ValueError("frozen review mismatch")
    elif (directory / "reviews.jsonl").exists():
        raise ValueError("missing review protocol")
    elif freeze:
        path.write_text(encode(expected))


def evaluate(root, directory, batches, rules):
    done = completed(directory / "predictions.jsonl", batches)
    jobs = screening(batches, done)
    review_protocol(directory, jobs)
    reviews = completed(directory / "reviews.jsonl", batches)
    report = {"model": ds.MODEL, "dataset": REVISION, "batches": len(batches), "completed": len(done),
              "review_batches": len(jobs), "reviewed": len(reviews),
              "split_batches": sorted(i for i, row in done.items() if "split" in row),
              "rules": len(rules), "targets": sum(map(len, batches)),
              "emitted": sum(row["emitted"] for row in done.values()), "cost": cost(directory)}
    report["complete"] = len(done) == len(batches) and reviews.keys() == jobs.keys()
    if not report["complete"]:
        return report
    # Only here do the annotation fields participate. Correct unit is the
    # anchor message; supporting quotes never count as independent successes.
    gold, changes, corpus = set(), set(), {}
    for domain, _, row in read_data(root):
        ref = domain + "/" + row["msg_node"]
        corpus[ref] = row["content"]
        if row["is_decision_point"]:
            gold.add(ref)
        if row["decision_type"] == "changed":
            changes.add(ref)
    accepted, kinds, change_calls, owners = set(), Counter(), set(), 0
    located = {item["target"] for row in done.values() for item in row["items"]}
    screened = {batches[i][j][0] for i in jobs for j in jobs[i]}
    reviewed = {item["target"] for row in reviews.values() for item in row["items"]}
    for i, row in reviews.items():
        proposals = {(batches[i][j][0], batches[i][j][1]): spec for j, spec in jobs[i].items()}
        for item in row["items"]:
            ref, prior, spec = item["target"], item["prior"], item["spec"]
            original = proposals.pop((ref, prior), None)
            if not original or any(spec.get(k) != original.get(k) for k in ("decision", "acceptance")):
                raise ValueError("review changed source")
            if any(k in spec and spec[k] != original.get(k) for k in ("reason", "owner")):
                raise ValueError("review added fields")
            if spec["kind"] != original["kind"] and (original["kind"], spec["kind"]) != ("change", "decision"):
                raise ValueError("review changed kind")
            ds.render(spec, corpus[ref], corpus[prior] if prior else None)
            if ref not in screened or ref in accepted or not ds.admissible(spec, corpus[ref], corpus[prior] if prior else None):
                raise ValueError("inconsistent review")
            clean = ds.finalize([(corpus[ref], corpus[prior] if prior else None)], {0: spec})
            if not clean:
                continue
            spec = clean[0]
            accepted.add(ref)
            kinds[spec["kind"]] += 1
            owners += "owner" in spec
            if spec["kind"] == "change":
                change_calls.add(ref)
    gate = {target[0] for batch in batches for target in batch}
    report.update(kinds=dict(kinds), owner_count=owners, messages=len(corpus),
                  strict_change=metrics(change_calls, changes))
    for name, selected in [("baseline", rules), ("routed", gate), ("located", located),
                           ("screened", screened), ("review", reviewed),
                           ("semantic", accepted), ("combined", rules | accepted)]:
        report[name] = {}
        for domain in ["all", *sorted(CORPORA)]:
            scope = {r for r in corpus if domain == "all" or r.startswith(domain + "/")}
            report[name][domain] = {**metrics(selected & scope, gold & scope),
                                    "change_hits": len(selected & changes & scope),
                                    "change_total": len(changes & scope)}
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("dataset", type=Path)
    cli.add_argument("directory", type=Path)
    cli.add_argument("--key-file", type=Path, help="Opt in to paid DashScope calls. First line is the key.")
    cli.add_argument("--cap-cny", type=float, default=0)
    cli.add_argument("--workers", type=int, choices=range(1, 17), default=4)
    cli.add_argument("--limit", type=int)
    cli.add_argument("--review", action="store_true", help="Run second pass after extraction")
    args = cli.parse_args()
    with exclusive(args.directory):
        batches, rules = prepare(args.dataset)
        protocol = {"dataset": REVISION, "model": ds.MODEL, "endpoint": ds.BASE, "batch": ds.BATCH,
                    "prompt": digest(ds.request_body([("t", None)])), "rules": digest(sorted(rules)),
                    "batches": digest(batches)}
        path = args.directory / "protocol.json"
        if path.exists() and json.loads(path.read_text()) != protocol:
            raise ValueError("frozen protocol mismatch")
        path.write_text(encode(protocol))
        if args.key_file:
            if not 0 < args.cap_cny <= 100:
                cli.error("Supply an explicit positive budget up to CNY 100.")
            token = args.key_file.read_text().splitlines()[0].strip()
            agent = Replay(args.directory, token, args.cap_cny)
            done = completed(agent.results, batches)
            remaining = [i for i in range(len(batches)) if i not in done][:args.limit]
            with ThreadPoolExecutor(args.workers) as pool:
                failures = Counter(r["batch"] for r in lines(agent.path) if r.get("status") == "invalid_response")
                def extract(i):
                    if failures[i] >= 3 and len(batches[i]) > 1:
                        agent.split(i, batches[i])
                    else:
                        agent.call(i, batches[i])
                list(pool.map(extract, remaining))
                done = completed(agent.results, batches)
                if args.review and len(done) == len(batches):
                    jobs = screening(batches, done)
                    review_protocol(args.directory, jobs, freeze=True)
                    reviewed = completed(args.directory / "reviews.jsonl", batches)
                    todo = [i for i in jobs if i not in reviewed][:args.limit]
                    list(pool.map(lambda i: agent.call(i, batches[i], jobs[i]), todo))
        report = evaluate(args.dataset, args.directory, batches, rules)
        (args.directory / "report.json").write_text(json.dumps(report, indent=2))
        print(encode(report))


if __name__ == "__main__":
    main()
