"""Replay pinned GroupMemBench conversations through shared Team contexts."""

import argparse
import hashlib
import html
import json
import os
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from math import log
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

import httpx
from quotemem.bench.evaluation import score_answer_alternatives
from quotemem.core.inference import default_retry_policy
from quotemem.providers.adapters import JsonTransport

from examples.aml_single import answer_questions, write_json
from examples.benchmark_queries import merge_ranked, plan_queries
from quotemem_team import rooms, semantic
from quotemem_team.search import terms
from quotemem_team.store import Store, digest


REVISION = "461f00c3e8a1a4a3a2ed5814b729014502c4702f"
CORPORA = {
    "Finance": ("a0809b4085a52017071ca953fafcedc94556da18", {
        "abstention": "a885eb99834491156e2e8298657da6b0ae99c11c",
        "knowledge_update": "a7ffb5841e1612aef0d864caf87bb39414e2f574",
        "multi_hop": "40dd7863085e99e596b389f23eb127cb19b83998",
        "temporal": "f7a4fa1d866d9baa932bb58f53b89a502aa8aaa2",
        "term_ambiguity": "cefaa4c77c92d162e96f4a5c04eb5f5ce6282660",
        "user_implicit": "4ccbf5e1e1220b6b8f4f58e2508d14107803242f",
    }),
    "Healthcare": ("8ca7208503c447f983b093eea4b775c69ec629a1", {
        "abstention": "71d40d03fb966236306a16eccfb260b9b92a8d09",
        "knowledge_update": "24b9678dce28e0b44a5c882d0c0550fa9269d234",
        "multi_hop": "31dca0f40019f2d248741f4c8f1e9ff33c88e66e",
        "temporal": "949296e27846b433ef538df31d8a4608336e460a",
        "term_ambiguity": "d844980e9cadf2bcf9e8ca454b76eae238b94f64",
        "user_implicit": "9067c53056ea17a70e234cf66745e521705e825c",
    }),
    "Technology": ("b0ccc6c9c8617e5618c2c7ee2c83947a35e91fb4", {
        "abstention": "7ba63c943c27fd7994fd7dea686de3de05b175ce",
        "knowledge_update": "ba704a4e20c5d3fd288c91da83a8f8d807ebd300",
        "multi_hop": "b99e0d1744ac4f555abdf54675939bce01f850a7",
        "temporal": "ad9af3a67b8d1aaf135f1a406e8a2dcd46fac4be",
        "term_ambiguity": "a36d7204ff9ea1f242f689306ff6cff0016882c1",
        "user_implicit": "98acd9c8632c19f29dee10971fe3ce971f02aa26",
    }),
    "Manufacturing": ("98cf46605654d48705f3dd9a11cbe8c895ed4407", {
        "abstention": "6fa569c12fd661c18848d75a57bca383119ba867",
        "knowledge_update": "ab2905ddf626415ef6ee14cce45936b855c282ab",
        "multi_hop": "3f60994a3ab832a3434242cb94311eec4ad8130e",
        "temporal": "e9fb8b0686a1b7d4e7cc7eb2d2a8add82e3e9be2",
        "term_ambiguity": "7ab8f4f8d190680bedc8eac3fb4ade2b7ef91969",
        "user_implicit": "7b97eaacc8106c58b1fc0e79eb6a1ff73385c303",
    }),
}
WORKSPACE = ROOM = "groupmem"
SCOPE = f"room:{ROOM}"


@dataclass(frozen=True)
class Question:
    case_id: str
    category: str
    asker: str
    query: str
    answer: str


def verified(path, expected):
    data = path.read_bytes()
    if hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() != expected:
        raise ValueError(f"{path} does not match the pinned Git blob")
    return data


def questions(root, domain, per_type):
    for category, blob in CORPORA[domain][1].items():
        path = root / "questions" / domain / f"{category}.jsonl"
        rows = [json.loads(line) for line in verified(path, blob).splitlines() if line.strip()]
        for row in rows[:per_type or None]:
            asker = row["asking_user_id"]
            yield Question(row["id"], category, asker, f"Asked by {asker}: {row['question']}", row["answer"])


def ordered_groups(messages, *, threaded):
    ordered = sorted(messages, key=lambda entry: (entry["timestamp"], entry["msg_node"]))
    if not threaded:
        yield ordered
        return
    roots = {}
    threads = {}
    for message in ordered:
        node = message["msg_node"]
        root = roots.get(message["reply_to"], node)
        roots[node] = root
        threads.setdefault(root, []).append(message)
    # Keep long conversations together. Batch short threads with the remaining
    # turns to avoid indexing a separate vector for every isolated comment.
    others = []
    for group in threads.values():
        if len(group) >= 4:
            yield group
        else:
            others.extend(group)
    yield sorted(others, key=lambda entry: (entry["timestamp"], entry["msg_node"]))


def chunks(channel, messages, size=8):
    entries = [(message, " ".join(message["content"].split())) for message in messages if message["content"].strip()]
    for start in range(0, len(entries), size):
        entries_slice = entries[start:start + size]
        lines = [f"{entry['timestamp']} {entry['author']} ({entry['role']}): {content}"
                 for entry, content in entries_slice]
        source = f"{channel} / {entries_slice[0][0]['msg_node']} / {entries_slice[-1][0]['msg_node']}"
        # Keep complete turns and use smaller chunks when a window exceeds the wire limit.
        assertion = channel + "\n" + "\n".join(lines)
        if len(assertion) <= 4000:
            yield source, assertion
        else:
            for (entry, _), line in zip(entries_slice, lines, strict=True):
                yield f"{channel} / {entry['msg_node']}", (channel + "\n" + line)[:4000]


def ingest(store, owner, transcripts, *, threaded, size=8):
    count = 0
    with store.transaction(write=True) as db:
        author = store.authenticate(db, WORKSPACE, owner)
        for channel, messages in transcripts.items():
            for group in ordered_groups(messages, threaded=threaded):
                for source, assertion in chunks(channel, group, size):
                    evidence = store.evidence(db, author, {
                        "quote": assertion, "source": source, "scope": SCOPE, "evidence_mode": "quote",
                    })
                    store.publish(db, author, {"key": f"groupmem-{count:05d}", "assertion": assertion,
                                               "evidence_id": evidence["evidence_id"], "scope": SCOPE})
                    count += 1
    return count


def rerank(transport, query, passages):
    if len(passages) <= 10:
        return passages
    response = transport.post("/api/v1/services/rerank/text-rerank/text-rerank", {
        "model": "qwen3.7-text-rerank",
        "input": {"query": query, "documents": passages},
        "parameters": {"top_n": 10, "return_documents": False},
    }, 10000, default_retry_policy())
    order = [row["index"] for row in response["output"]["results"]]
    if len(order) != 10 or len(set(order)) != 10 or any(type(i) is not int or i not in range(len(passages)) for i in order):
        raise ValueError("Malformed GroupMemBench reranker response")
    return [passages[i] for i in order]


def retrieve_contexts(store, cases, tokens, embed, *, limit):
    contexts = {}
    for case in cases:
        body = {"room_id": ROOM, "query": case.query, "shared_only": True,
                "max_items": limit, "budget_bytes": 65536}
        authorization = tokens[case.asker]
        vector = None
        if embed:
            for delay in (0, 1, 2, 4):
                if delay:
                    sleep(delay)
                vector = semantic.query_vector(store, WORKSPACE, authorization, body, embed)
                if vector is not None:
                    break
            if vector is None:
                raise RuntimeError(f"Semantic recall unavailable for {case.case_id}")
        with store.transaction(write=True) as db:
            reader = store.authenticate(db, WORKSPACE, authorization)
            view = store.build(db, reader, body, semantic_query=vector)
        contexts[case.case_id] = [f"{item['source']}\n{item['assertion']}" for item in view["items"]]
    return contexts


def score_contexts(args, cases, contexts):
    predictions = {p.case_id: p.answer for p in answer_questions(args, cases, contexts, max_tokens=160)}
    rows = []
    for case in cases:
        prediction = predictions.get(case.case_id)
        references = (case.answer, "I do not know.") if case.category == "abstention" else (case.answer,)
        f1, exact = score_answer_alternatives(prediction, references)
        rows.append({"id": case.case_id, "category": case.category, "f1": f1, "exact": exact,
                     "answered": prediction is not None})
    return {"answers": len(predictions), "contexts_digest": digest(contexts),
            "mean_f1": sum(row["f1"] for row in rows) / len(rows),
            "exact": sum(row["exact"] for row in rows), "cases": rows}


def bm25_contexts(args, cases, transcripts):
    from rank_bm25 import BM25Okapi

    def tokenize(value):
        return re.findall(r"[a-z0-9_]+", value.lower())

    documents = []
    if args.bm25_unit == "chunk":
        for channel, group in transcripts.items():
            for messages in ordered_groups(group, threaded=args.threaded):
                documents.extend((text, f"{source}\n{text}") for source, text in chunks(channel, messages, args.chunk_size))
    else:
        for channel, group in sorted(transcripts.items()):
            for entry in sorted(group, key=lambda item: (item["timestamp"], item["msg_node"])):
                content = html.unescape(entry["content"]).strip()
                metadata = {"user": entry["author"], "channel": channel,
                            **{name: entry.get(name) for name in (
                                "role", "phase_name", "topic", "timestamp", "reply_to", "msg_node",
                            )}}
                header = " / ".join(f"{name}={value}" for name, value in metadata.items() if value)
                documents.append((content, f"[{header}]\n{content}"))
    index = BM25Okapi([tokenize(content) for content, _ in documents])
    contexts = {}
    for case in cases:
        scores = index.get_scores(tokenize(f"{case.asker} {case.query.partition(': ')[2]}"))
        indices = sorted(range(len(scores)), key=scores.__getitem__, reverse=True)[:10]
        contexts[case.case_id] = [documents[position][1] for position in indices]
    return contexts


def mix_messages_and_threads(threads, messages):
    selected = list(threads[:6])
    normalized = [" ".join(passage.split()) for passage in selected]
    for passage in messages:
        body = " ".join(passage.partition("\n")[2].split())
        if body and not any(body in existing for existing in normalized):
            selected.append(passage)
            normalized.append(body)
        if len(selected) == 10:
            break
    selected.extend(passage for passage in threads[6:] if passage not in selected)
    return selected[:10]


def focus_thread_turns(question, threads):
    query = terms(question) - semantic.STOP_WORDS
    thread_lines = [passage.splitlines() for passage in threads]
    hits = [[terms(turn) & query for turn in lines[2:]] for lines in thread_lines]
    frequencies = Counter(term for matches in hits for turn in matches for term in turn)
    total = sum(map(len, hits))
    weights = {term: log((total + 1) / (count + 1)) for term, count in frequencies.items()}
    for passage, lines, matches in zip(threads, thread_lines, hits, strict=True):
        if len(matches) <= 3 or not any(matches):
            yield passage
            continue

        def window_score(start):
            return sum(weights[term] for term in sorted(set.union(*matches[start:start + 3])))

        start = max(range(len(matches) - 2), key=window_score)
        yield "\n".join(lines[:2] + lines[2 + start:5 + start])


WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def annotate_dates(passage):
    """Add the weekday and resolved relative dates to timestamped message lines."""
    lines = []
    for line in passage.splitlines():
        match = re.match(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})\s+(.*)$", line)
        if match is None:
            lines.append(line)
            continue
        day = datetime.strptime(match.group(1), "%Y-%m-%d")
        body = re.sub(r"\btoday\b", f"today ({day:%Y-%m-%d})", match.group(3), flags=re.IGNORECASE)
        body = re.sub(r"\btomorrow\b", f"tomorrow ({(day + timedelta(days=1)):%Y-%m-%d})", body,
                      flags=re.IGNORECASE)

        def resolve(match):
            key = match.group(0)[:3].title()
            if key not in WEEKDAYS:
                return match.group(0)
            delta = (WEEKDAYS.index(key) - day.weekday()) % 7
            return f"{match.group(0)} ({(day + timedelta(days=delta)):%Y-%m-%d})"

        body = re.sub(r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)(?:day|sday|nesday|rsday|urday)?\b", resolve, body,
                      flags=re.IGNORECASE)
        lines.append(f"{match.group(1)}{line[len(match.group(1))]}{match.group(2)} [{WEEKDAYS[day.weekday()]}] {body}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, required=True, help="Root of the pinned public repository")
    parser.add_argument("--domain", choices=tuple(CORPORA), default="Healthcare")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--export-contexts", action="store_true",
                        help="Export ranked passages without generating answers")
    parser.add_argument("--state-dir", type=Path, help="Keep an isolated benchmark index for resumable runs")
    parser.add_argument("--per-type", type=int, default=4, help="Use the first N questions per type, or 0 for all")
    parser.add_argument("--answer-model", default="qwen-flash")
    parser.add_argument("--answer-url", default="https://dashscope.aliyuncs.com/compatible-mode/v1")
    parser.add_argument("--semantic", action="store_true", help="Run hybrid recall in addition to keywords")
    parser.add_argument("--index-workers", type=int, choices=range(1, 5), default=semantic.INDEX_WORKERS)
    parser.add_argument("--threaded", action="store_true", help="Keep replies together during ingestion")
    parser.add_argument("--rerank", action="store_true", help="Also evaluate the hosted Model Studio reranker")
    parser.add_argument("--message-thread", action="store_true",
                        help="Also test mixing thread-level hybrid recall and message-level BM25")
    parser.add_argument("--focus-turns", action="store_true",
                        help="Also test shorter reply windows in the message and thread mixture")
    parser.add_argument("--annotate-dates", action="store_true",
                        help="Export an arm with weekdays and resolved relative dates")
    parser.add_argument("--chunk-size", type=int, default=8, help="Messages per chunk, 2-16 (default 8)")
    parser.add_argument("--plan-model", help="Test query decomposition with this answer-endpoint model")
    parser.add_argument("--plan-file", type=Path, help="Save or reuse exact query plans")
    parser.add_argument("--bm25-only", action="store_true", help="Use GroupMemBench's message-level lexical baseline")
    parser.add_argument("--bm25-unit", choices=("message", "chunk"), default="message",
                        help="Match upstream messages or Team's ingestion units for the BM25 control")
    args = parser.parse_args()
    if args.per_type < 0:
        parser.error("--per-type must be nonnegative")
    if not 2 <= args.chunk_size <= 16:
        parser.error("--chunk-size must be between 2 and 16")
    if args.rerank and not args.semantic:
        parser.error("--rerank requires --semantic")
    if args.message_thread and (not args.semantic or args.bm25_only or args.bm25_unit != "message"):
        parser.error("--message-thread requires hybrid recall and the message-level BM25 baseline")
    if args.focus_turns and (not args.message_thread or not args.threaded):
        parser.error("--focus-turns requires --message-thread and --threaded")
    if args.annotate_dates and (not args.message_thread or not args.export_contexts):
        parser.error("--annotate-dates requires --message-thread and --export-contexts")
    if args.plan_model and not args.rerank:
        parser.error("--plan-model requires --rerank")
    if args.plan_file and not args.plan_model:
        parser.error("--plan-file requires --plan-model")
    source = args.dataset_dir / "data" / "final" / args.domain / f"synthetic_domain_channels_rolevariants_{args.domain}.json"
    transcripts = json.loads(verified(source, CORPORA[args.domain][0]))
    cases = list(questions(args.dataset_dir, args.domain, args.per_type))
    result = {"revision": REVISION, "domain": args.domain, "question_count": len(cases), "channels": len(transcripts),
              "source_messages": sum(map(len, transcripts.values())), "answer_model": args.answer_model,
              "metric": "local_answer_token_f1_with_abstention_alternative"}
    if args.export_contexts:
        result.pop("answer_model")
        result["metric"] = "groupmembench_ranked_passages_v1"
        result["per_type"] = args.per_type

    def record(arm, contexts):
        if args.export_contexts:
            result[arm] = contexts
        else:
            result[arm] = score_contexts(args, cases, contexts)
            print(f"{arm}: {result[arm]['answers']}/{len(cases)}, F1 {result[arm]['mean_f1']:.3f}", flush=True)

    if args.bm25_only:
        arm = "upstream_bm25" if args.bm25_unit == "message" else "chunk_bm25"
        record(arm, bm25_contexts(args, cases, transcripts))
        write_json(args.output, result)
        return int(not args.export_contexts and result[arm]["answers"] != len(cases))
    with ExitStack() as stack:
        directory = args.state_dir or Path(stack.enter_context(TemporaryDirectory(prefix="team-groupmem-")))
        directory.mkdir(parents=True, exist_ok=True)
        stamp = directory / "benchmark.json"
        expected = {"revision": REVISION, "domain": args.domain, "threaded": args.threaded}
        if stamp.exists():
            if json.loads(stamp.read_text()) != expected:
                raise ValueError("Benchmark state belongs to a different corpus or ingestion layout")
        elif any(directory.iterdir()):
            raise ValueError("Benchmark state directory must be empty on the first run")
        else:
            write_json(stamp, expected)
        store = stack.enter_context(closing(Store(directory / "authority")))
        owner = "Bearer " + store.member(WORKSPACE, "benchmark-owner", "admin")
        tokens = {user: "Bearer " + store.member(WORKSPACE, user, "member")
                  for user in sorted({case.asker for case in cases})}
        with store.transaction(write=True) as db:
            actor = store.authenticate(db, WORKSPACE, owner)
            if not db.execute("SELECT 1 FROM rooms WHERE workspace=? AND id=?", (WORKSPACE, ROOM)).fetchone():
                rooms.create(db, actor, {"room_id": ROOM})
            for user in tokens:
                rooms.set_member(db, actor, ROOM, user, "member")
            records = db.execute("SELECT count(*) FROM memories WHERE workspace=? AND scope=?",
                                 (WORKSPACE, SCOPE)).fetchone()[0]
        if records == 0:
            records = ingest(store, owner, transcripts, threaded=args.threaded, size=args.chunk_size)
        print(f"GroupMemBench {args.domain}: {len(transcripts)} channels, {records} chunks, "
              f"{len(cases)} questions from {len(tokens)} reader accounts", flush=True)
        result.update(threaded=args.threaded, chunk_size=args.chunk_size, chunks=records)
        keyword_contexts = retrieve_contexts(store, cases, tokens, None, limit=10)
        record("keywords", keyword_contexts)
        if args.semantic:
            embed = stack.enter_context(semantic.open_embedder())
            if embed is None:
                raise ValueError("Set TEAM_SEMANTIC_EMBED_KEY for the hybrid arm")
            index_start = perf_counter()
            index = semantic.index_room(store, WORKSPACE, ROOM, embed, workers=args.index_workers)
            result["embedding_index_seconds"] = round(perf_counter() - index_start, 3)
            print(f"Indexed {index['indexed']} chunks in {result['embedding_index_seconds']:.1f} s", flush=True)
            if index["indexed"] != records:
                raise RuntimeError("The semantic index has incomplete coverage")
            candidates = retrieve_contexts(store, cases, tokens, embed, limit=30 if args.rerank else 10)
            record("hybrid", {case: passages[:10] for case, passages in candidates.items()})
            if args.message_thread:
                messages = bm25_contexts(args, cases, transcripts)
                record("message_thread_hybrid", {
                    case: mix_messages_and_threads(passages[:10], messages[case])
                    for case, passages in candidates.items()
                })
                if args.annotate_dates:
                    record("annotated", {
                        case_id: [annotate_dates(passage) for passage in passages]
                        for case_id, passages in result["message_thread_hybrid"].items()
                    })
                if args.focus_turns:
                    record("focused_mixed", {
                        case.case_id: mix_messages_and_threads(
                            list(focus_thread_turns(case.query.partition(": ")[2], candidates[case.case_id][:10])),
                            messages[case.case_id],
                        ) for case in cases
                    })
            if args.rerank:
                key = os.environ.get("GROUPMEM_RERANK_API_KEY", "").strip()
                if not key:
                    raise ValueError("Set GROUPMEM_RERANK_API_KEY for the hosted reranking arm")
                client = stack.enter_context(httpx.Client(follow_redirects=False))
                reranker = JsonTransport(client, semantic.MODEL_STUDIO, key)
                with ThreadPoolExecutor(max_workers=2) as pool:
                    ranks = pool.map(lambda case: rerank(reranker, case.query, candidates[case.case_id]), cases)
                    reranked = {case.case_id: passages for case, passages in zip(cases, ranks, strict=True)}
                record("reranked", reranked)
                if args.plan_model:
                    plans, fallbacks = plan_queries(cases, args.plan_model, args.answer_url, args.plan_file)
                    result["search_planner"] = {"model": args.plan_model, "queries": sum(map(len, plans.values())),
                                                "fallbacks": fallbacks}
                    expanded = {}
                    for case in cases:
                        probes = [replace(case, query=f"Asked by {case.asker}: {query}",
                                          case_id=f"{case.case_id}:facet-{index}")
                                  for index, query in enumerate(plans[case.case_id])]
                        evidence = retrieve_contexts(store, probes, tokens, embed, limit=8)
                        expanded[case.case_id] = merge_ranked(
                            candidates[case.case_id], [evidence[probe.case_id] for probe in probes],
                            limit=30, reserve=12,
                        )
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        ranks = pool.map(lambda case: rerank(reranker, case.query, expanded[case.case_id]), cases)
                        record("facets_reranked", dict(zip((case.case_id for case in cases), ranks, strict=True)))
    write_json(args.output, result)
    return int(not args.export_contexts and any(result[arm]["answers"] != len(cases)
                                               for arm in ("keywords", "hybrid", "message_thread_hybrid", "focused_mixed", "reranked",
                                                           "facets_reranked")
                                               if arm in result))


if __name__ == "__main__":
    raise SystemExit(main())
