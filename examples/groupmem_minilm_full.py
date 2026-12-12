"""Replay every GroupMemBench question with fresh source selection and local reranking."""

import argparse
from contextlib import contextmanager
from decimal import Decimal
import fcntl
from itertools import zip_longest
import json
from pathlib import Path
import subprocess
import sys

import numpy as np

from examples.groupmem_alternative_answers import load_alternatives
from examples.groupmem_best_full import linked_input
from examples.groupmem_calendar_safe_guard import calendar_request, review_disputed_fact
from examples.groupmem_claim_review import ReviewSources
from examples.groupmem_guarded_reader import needs_review
from examples.groupmem_team_evidence import compact_prefix, source_bank
from quotemem_team.team_evidence import interleave, reader_prompt
from examples.groupmem_local_evidence_answer_trial import EXTRA_TOKENS, extend
from examples.groupmem_topic_time import TopicTime
from examples.groupmem_topic_time_trial import best_sources, unique


BUDGET = Decimal("54")
PROJECT_CAP = Decimal("650")
BANK_SIZE = 100
PACKING_CANDIDATES = 36


@contextmanager
def import_from(path):
    sys.path.insert(0, str(path))
    try:
        yield
    finally:
        sys.path.remove(str(path))


class OriginalSupplement:
    """Rerank a question's unused source IDs inside its authorized archive."""

    def __init__(self, archive, score, *, team_sources=False):
        self.team_sources = team_sources
        self.archive = archive
        self.route = TopicTime(archive)
        self.visible = ReviewSources(archive)
        self.nodes = sorted(archive.transcript.by_node)
        self.positions = {node: i for i, node in enumerate(self.nodes)}
        self.score = score

    def packet(self, question, prefix, opened, query_scores, measure):
        seen = {item["node"] for item in self.visible.packets(prefix)} | set(opened)
        seeds = self.route.anchors(question, opened=opened)
        _, scope, _ = self.route.pools(seeds, exclude=seen)
        # Match the 48-case MiniLM pilot: rank full topics identified by time windows.
        topic = best_sources(scope, self.positions, query_scores, BANK_SIZE)
        nearest = [self.nodes[i] for i in np.argsort(-query_scores, kind="stable")
                   if self.nodes[i] not in seen][:BANK_SIZE]
        if self.team_sources:
            prefix = compact_prefix(prefix, self.visible)
            bank = source_bank(topic, nearest, scope, self.archive.transcript, question, BANK_SIZE)
        else:
            bank = unique(topic, nearest, count=BANK_SIZE)
        originals = [self.archive.transcript.by_node[node].render() for node in bank]
        scores = self.score(question, originals)
        if self.team_sources:
            return extend(prefix, interleave(bank, scores)[:PACKING_CANDIDATES], self.archive, measure)
        order = sorted(zip(scores, bank, strict=True), key=lambda item: -item[0])
        ranked = unique([node for lane in zip_longest(bank, (node for _, node in order)) for node in lane],
                        count=PACKING_CANDIDATES)
        return extend(prefix, ranked, self.archive, measure)


def build(assets, output, ledger, *, disagreement_archives=(), budget=BUDGET, project_cap=PROJECT_CAP,
          team_evidence=None):
    frozen = assets / "groupmem-main-52e2c3d-full-20261208"
    with import_from(frozen):
        from prepare import load

        engine = load("minilm_selective_replay", frozen / "run.py")

    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    revision_file = output / "source-commit"
    if not revision_file.exists():
        revision_file.write_text(revision + "\n")
    if revision_file.read_text().strip() != revision:
        raise ValueError("Run the original experiment commit to resume or audit")

    grader = load("minilm_full_hashes", engine.COMPARISON / "run.py")
    hash_file = grader.sha
    protocol = json.loads((frozen / "protocol.json").read_text())
    alternative_answers, alternative_manifests = {}, {}
    if disagreement_archives:
        alternative_answers, alternative_manifests = load_alternatives(disagreement_archives, protocol)
    for name in ("prepare.py", "previews.jsonl"):
        source = frozen / name
        if hash_file(source) != protocol["file_hashes"][str(source)]:
            raise ValueError(f"Unexpected content for {source}")
        linked_input(output / name, source)

    rerank = assets / "groupmem-evidence-paths-20261205"
    local_protocol = assets / "groupmem-deep-rerank-20261208/minilm-protocol.json"
    minilm = json.loads(local_protocol.read_text())["engine"]
    span = assets / "groupmem-source-spans-20261205"
    dense_protocol = span / "encode-protocol.json"
    bge = json.loads(dense_protocol.read_text())
    expected = {
        rerank / "offline.py": minilm["wrapper_hash"],
        rerank / "model/model_qint8_arm64.onnx": minilm["checkpoint_hash"],
        rerank / "model/tokenizer.json": minilm["tokenizer_hash"],
        span / "encode.py": bge["editor_sha256"],
        span / "model/model_quantized.onnx": bge["model_hash"],
        span / "model/tokenizer.json": bge["tokenizer_hash"],
    }
    for file, fingerprint in expected.items():
        if hash_file(file) != fingerprint:
            raise ValueError(f"Unexpected local model asset {file}")

    engines = load("minilm_full_local_reranker", rerank / "offline.py")
    reranker = engines.LocalRerank(rerank / "model", threads=3)
    adapter = load("minilm_full_bge", span / "encode.py")
    dense = adapter.Embedder(span / "model", threads=6)

    engine.RUN, engine.PRIOR_COST = output, ledger
    if not (budget.is_finite() and project_cap.is_finite() and 0 < budget <= project_cap):
        raise ValueError("Expected positive finite run and project budget caps")
    engine.CAP, engine.TOTAL = budget, project_cap
    write = engine.write
    paths = [Path(__file__), local_protocol, dense_protocol, *expected]
    if team_evidence:
        paths.extend([Path("examples/groupmem_team_evidence.py"), Path("quotemem_team/team_evidence.py")])
    paths.extend(Path("examples") / f"groupmem_{name}.py" for name in
                 ("topic_time", "topic_time_trial", "local_evidence_answer_trial", "claim_review"))

    if disagreement_archives:
        paths.extend(Path("examples") / f"groupmem_{name}.py" for name in
                     ("guarded_reader", "calendar_safe_guard", "alternative_answers", "archive_answerability", "archive_agent", "bridges"))

    with import_from(assets / "groupmem-contextual-index-20261207"):
        from compare_dense import raw_vectors

    class Replay(engine.Replay):
        def __init__(self):
            # The base runner calls write_protocol before building local query scores.
            super().__init__(frozen / "tokenizer.zip")
            if self.prompts is None or grader.digest(self.prompts) != protocol["prompts_sha256"]:
                raise ValueError("Expected the same reader and judge as the historical full runs")
            self.provider.peak = lambda now: True
            self.query_scores = {}
            self.supplements = {}
            for domain, index in self.indices.items():
                archive = index.episodes
                nodes = sorted(archive.transcript.by_node)
                folder, _ = raw_vectors(domain.title(), nodes)
                identity = assets / "groupmem-contextual-index-20261207" / f"bge-{domain}/complete.json"
                manifest = json.loads(identity.read_text())["shards"]
                shards = []
                for name, entry in sorted(manifest.items()):
                    path = folder / name
                    if hash_file(path) != entry["baseline_sha256"]:
                        raise ValueError(f"Unexpected source embedding shard {path}")
                    shards.append(np.load(path, allow_pickle=False))
                documents = np.concatenate(shards).astype(np.float32)
                if documents.shape != (len(nodes), 384):
                    raise ValueError(f"Embedding order does not match {domain}")
                self.supplements[domain] = OriginalSupplement(
                    archive, reranker.score, team_sources=team_evidence in ("sources", "both"))
                cases = [case for case, (name, _) in self.tasks.items() if name == domain]
                questions = [adapter.QUERY_PREFIX + self.tasks[case][1]["question"] for case in cases]
                rows = dense.encode(questions) @ documents.T
                self.query_scores.update(zip(cases, rows, strict=True))
                print(f"Prepared {domain}: {len(cases)} queries for {len(nodes)} original messages.", flush=True)

        def evaluate(self, case, call, *, audit=False):
            domain, item = self.tasks[case]
            index = self.indices[domain]
            deck = self.decks[case]
            entry = self.originals[case]
            baseline = entry["passages"]
            assert self.measure(baseline) == entry["tokens"]
            previews = []
            for offset in deck["ids"]:
                message = index.transcript.by_node[offset["id"]]
                phase = index.episodes.episodes[index.episodes.membership[message.node]].phase
                left, right = offset["start"], offset["end"]
                assert 0 <= left < right <= len(message.text)
                if audit:
                    assert any(span.start == left and span.end == right for span in engine.spans(message))
                previews.append(engine.Preview(engine.SourceSpan(message, left, right), phase))
            assert self.count("\n".join(preview.render() for preview in previews)) == deck["tokens"] <= 6800
            ask, author = item["question"], item["asking_user_id"]
            request = engine.selection_prompt(ask, author, previews)
            selection, end = call(case, "select", engine.SELECT, request, False, 1200)
            if engine.decode(selection) is None or end == "length":
                selection, end = call(case, "select_retry", engine.SELECT, request + "\nReturn the JSON object only.",
                                      False, 1900)
            opened = index.open(previews, selection, ask)
            ids = [message.node for message in opened]
            originals = []
            for message in opened:
                phase = index.episodes.episodes[index.episodes.membership[message.node]].phase
                rendered = message.render()
                originals.append(f"{rendered}\nConversation phase: {phase}" if phase else rendered)
            prefix = engine.reader_context(baseline, originals, self.measure, entry["tokens"])
            assert prefix[:3] == baseline[:3] and self.measure(prefix) <= entry["tokens"]
            supplement = self.supplements[domain].packet(ask, prefix, ids, self.query_scores[case], self.measure)
            evidence = supplement["context"]
            numbered = "\n\n".join(f"[{i}] {passage}" for i, passage in enumerate(evidence, 1))
            asker = f"Asking user: {author}\n\n" if author else ""
            prompt = (f"{asker}Question:\n{ask}\n\nRetrieved passages:\n{numbered}\n\n"
                      "Answer the question using the retrieved passages.")
            system = self.prompts["agent"]
            if team_evidence in ("roles", "both"):
                system = reader_prompt(system, ask)
            for stage, thinking in (("answer", True), ("answer_retry", False)):
                response, end = call(case, stage, system, prompt, thinking, 8192)
                _, answer = self.parser["split_reasoning_and_final"](response)
                if answer and end != "length":
                    break
            else:
                raise ValueError("incomplete answer")
            review_record = {}
            if disagreement_archives:
                draft = answer
                alternatives = alternative_answers[case]
                visible = self.supplements[domain].visible
                disputed = not calendar_request(ask) and needs_review(draft, alternatives)
                originals = visible.packets(evidence) if disputed else []
                decision = review_disputed_fact(ask, author, draft, alternatives, originals,
                                                lambda *request: call(case, *request))
                answer = decision.answer
                review_record["disagreement_review"] = {
                    "draft": draft, "reviewed": decision.reviewed, "source": decision.source,
                    "quote": decision.quote, "kept_date": decision.kept_date,
                }
            rubric = f"Question:\n{ask}\n\nGold Answer:\n{item['answer']}\n\nAgent Answer:\n{answer}\n"
            for stage in ("judge", "judge_retry"):
                response, end = call(case, stage, self.prompts["judge"], rubric, False, 2048)
                verdict = self.parser["parse_judgment"](response)
                if verdict is not None and end != "length":
                    break
            else:
                raise ValueError("incomplete verdict")
            return {
                "case": case, "category": item["id"].rsplit("_", 1)[0], "answer": answer, "correct": verdict,
                **review_record, "opened": ids, "preview_count": len(previews), "preview_tokens": deck["tokens"],
                "reader_tokens": self.measure(evidence), "evidence": evidence,
                "evidence_sha256": grader.digest(evidence), "selection": selection,
                "selection_valid": engine.decode(selection) is not None, "answer_retry": not thinking,
                "supplement": supplement["new_nodes"], "supplement_tokens": supplement["extra_tokens"],
            }

    def write_protocol(path, value, *, fixed=False):
        if path.name == "protocol.json":
            if team_evidence:
                value["team_evidence"] = team_evidence
            value.update(
                policy="selective original reads plus topic-dense search and MiniLM on unseen originals",
                supplemental_input="question, fresh opened IDs, visible original IDs, and scoped source index",
                supplemental_limits={"sources": 10, "tokens": EXTRA_TOKENS, "bank": BANK_SIZE,
                                     "candidates": PACKING_CANDIDATES},
                cost_basis="peak rates without cache discounts",
            )
            if disagreement_archives:
                value["alternative_answer_archives"] = alternative_manifests
                value["review_policy"] = "Review disputed facts against original messages and preserve explicit time answers"
            value["file_hashes"].update({str(file.resolve()): hash_file(file) for file in paths})
            for name in ("finance", "healthcare", "manufacturing", "technology"):
                manifest = assets / "groupmem-contextual-index-20261207" / f"bge-{name}/complete.json"
                value["file_hashes"][str(manifest)] = hash_file(manifest)
        return write(path, value, fixed=fixed)

    engine.write = write_protocol
    return Replay()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--team-evidence", choices=("roles", "sources", "both"),
                     help="Opt into scoped reader guidance, cross-topic sourcing with deduplication, or both.")
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--disagreement-archives", type=Path, nargs=3, metavar=("RUN1", "RUN2", "RUN3"),
                     help="Enable the guarded reader using three completed, scope-matched answer archives.")
    cli.add_argument("--budget-ledger", type=Path, required=True)
    cli.add_argument("--run-cap", type=Decimal, default=BUDGET, help="Maximum additional spend in CNY")
    cli.add_argument("--project-cap", type=Decimal, default=PROJECT_CAP, help="Cumulative budget in CNY")
    cli.add_argument("--key-file", type=Path)
    cli.add_argument("--workers", type=int, default=20, choices=range(1, 33))
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--audit", action="store_true")
    mode.add_argument("--preflight", action="store_true")
    args = cli.parse_args()
    if not (args.audit or args.preflight or args.key_file):
        cli.error("--key-file is required for the live run")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        replay = build(args.assets.resolve(), output, args.budget_ledger.resolve(),
                       disagreement_archives=args.disagreement_archives or (),
                       budget=args.run_cap, project_cap=args.project_cap, team_evidence=args.team_evidence)
        if args.audit:
            replay.audit()
        elif args.preflight:
            for domain, item in {domain: item for domain, item in replay.tasks.values()}.items():
                case = f"{domain}/{item['id']}"
                prefix = replay.originals[case]["passages"]
                _, record = replay.tasks[case]
                packet = replay.supplements[domain].packet(
                    record["question"], prefix, [], replay.query_scores[case], replay.measure
                )
                if replay.supplements[domain].team_sources:
                    prefix = compact_prefix(prefix, replay.supplements[domain].visible)
                assert packet["context"][:len(prefix)] == prefix and 0 < packet["extra_tokens"] <= EXTRA_TOKENS
                print(f"Verified {len(packet['new_nodes'])} new original messages for {domain}.", flush=True)
        else:
            return replay.live(args.key_file, args.workers, len(replay.roster))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
