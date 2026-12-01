"""One public LoCoMo-Refined conversation through QuoteMem and the Team API."""

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.request import urlopen

import httpx
from pydantic import TypeAdapter
from quotemem.bench.acquire import download_dataset
from quotemem.bench.datasets import BenchmarkSource, load_dataset, read_source_json, select_conversations
from quotemem.bench.evaluation import Prediction, score_predictions

from quotemem_team import receipts, semantic
from quotemem_team.__main__ import handler
from quotemem_team.client import WorkspaceClient
from quotemem_team.store import Store, digest


ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = "aml-solo"
ROOM = "locomo"


def write_json(path, payload):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def serve(stack, factory):
    service = ThreadingHTTPServer(("127.0.0.1", 0), factory)
    worker = Thread(target=service.serve_forever, daemon=True)
    stack.callback(worker.join)
    stack.callback(service.server_close)
    stack.callback(service.shutdown)
    worker.start()
    return f"http://127.0.0.1:{service.server_port}"


def upstream(args, conversation):
    with socket.socket() as binding:
        binding.bind(("127.0.0.1", 0))
        port = binding.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    token = secrets.token_urlsafe(32)
    env = {**os.environ, "QUOTEMEM_HTTP_AUTH_SECRET": token, "QUOTEMEM_BENCH_TOKEN": token,
           "QUOTEMEM_JOB_ID": "team-receipts-aml-solo"}
    binary = Path(sys.executable).with_name("quotemem")
    contexts = args.output / "quotemem-contexts.json"
    workspace = args.native_workspace or args.output / "quotemem"
    with (args.output / "quotemem-service.log").open("x") as log:
        service = subprocess.Popen([str(binary), "bench", "serve", "--workspace", str(workspace),
                                    "--host", "127.0.0.1", "--port", str(port), "--add-mode", "lean-local"],
                                   stdout=log, stderr=log, env=env)
        try:
            for _ in range(100):
                if service.poll() is not None:
                    raise RuntimeError("QuoteMem benchmark service exited. See quotemem-service.log.")
                try:
                    with urlopen(base + "/health", timeout=1):
                        break
                except OSError:
                    time.sleep(0.2)
            else:
                raise RuntimeError("QuoteMem benchmark service did not become ready")
            report = args.output / "quotemem-replay.json"
            argv = [sys.executable, "-m", "quotemem.bench.cli", "--sources", str(args.sources),
                    "--dataset", str(args.dataset), "--variant", "refined", "--conversation-id", conversation,
                    "--output", str(report), "replay", "--base-url", base, "--run-id", "withdrawal-solo",
                    "--auth-mode", "bearer", "--top-k", "10", "--trial-key", "withdrawal-solo",
                    "--search-contexts-output", str(contexts)]
            with (args.output / "quotemem-replay.log").open("x") as replay_log:
                status = subprocess.run(argv, env=env, stdout=replay_log, stderr=replay_log,
                                        timeout=args.native_replay_timeout).returncode
            if status:
                print(f"QuoteMem benchmark replay exited {status}. See quotemem-replay.log.", flush=True)
            return status
        finally:
            service.terminate()
            try:
                service.wait(timeout=20)
            except subprocess.TimeoutExpired:
                service.kill()
                service.wait()


def ingest(client, sessions):
    messages = {}
    for session in sessions:
        for message in session.messages:
            source = client.post("evidence", {"scope": f"room:{ROOM}", "evidence_mode": "quote",
                                 "source": f"{session.source_date} {message.message_id}", "quote": message.content})
            revision = client.post("memories", {"scope": f"room:{ROOM}", "evidence_id": source["evidence_id"],
                                   "key": message.message_id, "assertion": message.content, "allow_declared": True})
            client.post(f"memories/{revision['revision_id']}/confirm", {})
            messages[message.message_id] = {**source, **revision, "content": message.content}
    return messages


def context(client, query, limit=10):
    return client.post("contexts", {"room_id": ROOM, "query": query, "max_items": limit,
                                    "shared_only": True, "budget_bytes": 65536})


class DshObserver(BaseHTTPRequestHandler):
    """Capture the real DSH prompt and return a deterministic Messages response."""

    def log_message(self, *_):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(request)
        usage = {"input_tokens": 1, "output_tokens": 1}
        events = [
            {"type": "message_start", "message": {"id": "msg_aml_solo", "type": "message", "role": "assistant",
             "model": request["model"], "content": [], "usage": usage, "stop_reason": None, "stop_sequence": None}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Observed."}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": usage},
            {"type": "message_stop"},
        ]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in events:
            self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())


def dsh_observer(stack):
    observed = []

    class Observer(DshObserver):
        def __init__(self, request, address, server):
            server.requests = observed
            super().__init__(request, address, server)

    return serve(stack, Observer), observed


def dsh_turn(args, env, query, requests, session=None):
    requests.clear()
    resume = ["--session-id", session] if session else []
    output = subprocess.check_output([args.dsh_bin, "--profile", "headless", "--json", *resume, query],
                                     cwd=args.output, env=env, text=True, timeout=60)
    events = [json.loads(line) for line in output.splitlines()]
    main = next(request for request in requests if any(tool["name"] == "memory_context" for tool in request.get("tools", [])))
    return events[0]["sessionId"], json.dumps(main["messages"], ensure_ascii=False)


def withdrawal_checks(args, stack, client, cases, messages, public):
    dsh_env = None
    if args.dsh_bin:
        provider, requests = dsh_observer(stack)
        dsh_env = {"PATH": os.environ["PATH"], "DEEPSEEK_API_KEY": "fixture", "DEEPSEEK_BASE_URL": provider,
                   "DSH_HOME": str(args.output / "dsh"), "DSH_AGENTS_HOME": str(args.output / "dsh-agent"),
                   "DSH_TELEMETRY_DISABLED": "1", "TEAM_URL": client.base.rsplit("/v1/", 1)[0],
                   "TEAM_WORKSPACE": WORKSPACE, "TEAM_ROOM_ID": ROOM, "TEAM_TOKEN": client.token}
        subprocess.run([args.dsh_bin, "plugin", "--profile", "headless", "add", "--offline",
                        str(ROOT / "quotemem_team/dsh_native")], cwd=args.output, env=dsh_env, stdout=subprocess.DEVNULL,
                       check=True, timeout=60)
    checks = []
    seen = set()
    dsh_checked = False
    for case in cases:
        if len(checks) == 5:
            break
        ref = next((ref for ref in case.evidence_message_ids if ref in messages and ref not in seen), None)
        if ref is None:
            continue
        seen.add(ref)
        target = messages[ref]
        revision = target["revision_id"]
        before = context(client, case.query)
        previous = {item["revision_id"] for item in before["items"]}
        matched = revision in previous
        probe = target["content"].strip()[:2000]
        exact_before = any(item["revision_id"] == revision for item in context(client, probe)["items"])
        if dsh_env and not dsh_checked:
            session, prompt = dsh_turn(args, dsh_env, probe, requests)
            dsh_matched = revision in prompt
        else:
            dsh_matched = False
        receipt = client.post(f"evidence/{target['evidence_id']}/withdraw", {}, operation_id=f"aml:{ref}")
        artifact = client.post(f"receipts/{receipt['receipt_id']}/read", {})
        result = receipts.verify(artifact, public.read_bytes())
        write_json(args.output / f"receipt-{len(checks) + 1}.json", artifact)
        refreshed = client.post(f"contexts/{before['context_id']}/refresh", {"generation": before["generation"]})
        removed = revision in refreshed["remove"]
        stable = (previous - {revision}) <= set(refreshed["order"])
        dsh_pass = None
        if dsh_matched:
            resumed, prompt = dsh_turn(args, dsh_env, probe, requests, session)
            dsh_pass = resumed == session and revision not in prompt
            dsh_checked = True
        # An exact source probe runs even when the original question missed its gold evidence.
        after = context(client, probe)
        absent = all(item["revision_id"] != revision for item in after["items"])
        checks.append({"case_id": case.case_id, "source_message_id": ref, "question_hit_before": matched,
                       "removed_from_refresh": removed, "exact_source_present_before": exact_before,
                       "exact_source_absent": absent, "unrelated_items_kept": stable,
                       "receipt_verified": result["verified"], "receipt_id": receipt["receipt_id"],
                       "dsh_same_session_pass": dsh_pass})
    return checks


def team(args, corpus):
    with ExitStack() as stack:
        store = stack.enter_context(closing(Store(args.output / "team-authority")))
        private = args.output / "signer.pem"
        public = args.output / "public.pem"
        receipts.keygen(private, public)
        os.environ["TEAM_RECEIPT_SIGNING_KEY"] = str(private)
        token = store.member(WORKSPACE, "reader", "admin")
        embed = stack.enter_context(semantic.open_embedder()) if args.semantic else None
        if args.semantic and embed is None:
            raise ValueError("Set TEAM_SEMANTIC_EMBED_KEY for semantic replay")
        client = WorkspaceClient(serve(stack, handler(store, embed=embed)), WORKSPACE, token)
        client.post("rooms", {"room_id": ROOM})
        messages = ingest(client, corpus.cases[0].sessions)
        if embed is not None:
            index = semantic.index_room(store, WORKSPACE, ROOM, embed)
            print(f"Semantic index: {index['indexed']}/{index['eligible']} shared records", flush=True)
            if index["indexed"] != index["eligible"]:
                raise ValueError("Semantic index was incomplete")
        contexts = {}
        ranking = {}
        hybrid_count = 0
        refs = {message["revision_id"]: ref for ref, message in messages.items()}
        for case in corpus.cases:
            result = context(client, case.query)
            hybrid_count += result.get("retrieval_mode") == "hybrid"
            items = result["items"]
            contexts[case.case_id] = [f"{item['source']}\n{item['assertion']}" for item in items]
            ranking[case.case_id] = [refs[item["revision_id"]] for item in items]
        write_json(args.output / "team-contexts.json", contexts)
        gold = {case.case_id: set(case.evidence_message_ids) for case in corpus.cases if case.evidence_message_ids}
        retrieved = {case: set(ranking[case]) for case in gold}
        write_json(args.output / "team-retrieval.json", {
            "conversation": corpus.cases[0].cluster_id,
            "semantic": args.semantic, "case_count": len(corpus.cases), "cases_with_evidence": len(gold),
            "hybrid_queries": hybrid_count,
            "any_evidence_at_10": sum(bool(expected & retrieved[case]) for case, expected in gold.items()),
            "all_evidence_at_10": sum(expected <= retrieved[case] for case, expected in gold.items()),
            "gold_messages_retrieved": sum(len(expected & retrieved[case]) for case, expected in gold.items()),
            "gold_messages_total": sum(map(len, gold.values())), "ranked_source_message_ids": ranking,
        })
        checks = withdrawal_checks(args, stack, client, corpus.cases, messages, public)
        write_json(args.output / "withdrawal-checks.json", checks)
        del os.environ["TEAM_RECEIPT_SIGNING_KEY"]
    failures = [check for check in checks if not (check["receipt_verified"] and check["exact_source_present_before"]
                and check["exact_source_absent"] and check["unrelated_items_kept"]
                and (not check["question_hit_before"] or check["removed_from_refresh"])
                and check["dsh_same_session_pass"] is not False)]
    print(f"Team replay: {len(messages)} messages, {len(contexts)} questions, {len(checks)} withdrawal cases", flush=True)
    return int(bool(failures) or len(checks) != 5 or (args.semantic and hybrid_count != len(corpus.cases))
               or (args.dsh_bin is not None and not any(c["dsh_same_session_pass"] for c in checks)))


def answer_questions(args, cases, contexts, *, max_tokens=80, retries=0):
    key = os.environ.get("AML_ANSWER_API_KEY")
    if not key:
        raise ValueError("Set AML_ANSWER_API_KEY for the optional answer-model pass")
    with httpx.Client(base_url=args.answer_url.rstrip("/") + "/", headers={"Authorization": f"Bearer {key}"},
                      timeout=45, follow_redirects=False) as client:
        def answer(case):
            if case.case_id not in contexts:
                return None
            text = "\n\n".join(contexts[case.case_id])
            request = {"model": args.answer_model, "temperature": 0, "max_tokens": max_tokens, "messages": [
                {"role": "system", "content": "Answer as briefly as possible using only the supplied memory. "
                                               "If the evidence is insufficient, answer I do not know."},
                {"role": "user", "content": f"Memory:\n{text}\n\nQuestion: {case.query}"},
            ]}
            for attempt in range(retries + 1):
                try:
                    response = client.post("chat/completions", json=request)
                    response.raise_for_status()
                    return Prediction(case_id=case.case_id, answer=response.json()["choices"][0]["message"]["content"])
                except httpx.HTTPStatusError as error:
                    if error.response.status_code not in (408, 409, 429) and error.response.status_code < 500:
                        return None
                except httpx.TransportError:
                    pass
                except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError):
                    return None
                if attempt < retries:
                    time.sleep(2 ** attempt)
            return None
        with ThreadPoolExecutor(max_workers=4) as pool:
            return [value for value in pool.map(answer, cases) if value is not None]


def score(args, corpus, arm, contexts):
    if not args.answer_model:
        return 0
    if not contexts:
        return 1
    predictions = answer_questions(args, corpus.cases, contexts)
    report = asdict(score_predictions(corpus, predictions))
    report.update(answer_model=args.answer_model, contexts_digest=digest(contexts))
    write_json(args.output / f"{arm}-scores.json", report)
    print(f"{arm}: {report['prediction_count']}/{report['case_count']} answers, F1 {report['mean_f1']:.3f}", flush=True)
    return int(report["prediction_count"] != report["case_count"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--sources", type=Path, required=True)
    cli.add_argument("--dataset", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--conversation-id")
    cli.add_argument("--arm", choices=("both", "quotemem", "team"), default="both")
    cli.add_argument("--dsh-bin")
    cli.add_argument("--semantic", action="store_true")
    cli.add_argument("--answer-model")
    cli.add_argument("--answer-url", default="https://dashscope.aliyuncs.com/compatible-mode/v1")
    cli.add_argument("--native-workspace", type=Path,
                     help="Reuse a stopped native QuoteMem workspace with the same corpus and provider config")
    cli.add_argument("--native-replay-timeout", type=int, default=3600, metavar="SECONDS")
    args = cli.parse_args()
    if args.native_replay_timeout < 1:
        cli.error("--native-replay-timeout must be positive")
    os.umask(0o077)
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    sources = TypeAdapter(list[BenchmarkSource]).validate_python(read_source_json(args.sources))
    source, = [source for source in sources if source.variant == "refined" and source.dataset == "locomo_refined"]
    if not args.dataset.exists():
        with httpx.Client(timeout=30, follow_redirects=True) as client:
            download_dataset(source, args.dataset, client)
    raw = load_dataset(args.dataset, source)
    conversation = args.conversation_id or min(case.cluster_id for case in raw.cases)
    corpus = select_conversations(raw, [conversation])
    print(f"LoCoMo-Refined {conversation}: {len(corpus.cases)} public questions", flush=True)
    failed = 0
    if args.arm in ("both", "team"):
        failed |= team(args, corpus)
        failed |= score(args, corpus, "team", read_source_json(args.output / "team-contexts.json"))
    if args.arm in ("both", "quotemem"):
        failed |= int(upstream(args, conversation) != 0)
        path = args.output / "quotemem-contexts.json"
        if path.exists():
            contexts = {row["case_id"]: [item["content"] for item in json.loads(row["search_response_json"])["data"]]
                        for row in read_source_json(path)}
            failed |= score(args, corpus, "quotemem", contexts)
    return failed


if __name__ == "__main__":
    raise SystemExit(main())
