"""Replay the pinned GroupMemBench Healthcare corpus through shared Team contexts."""

import argparse
import hashlib
import json
from contextlib import ExitStack, closing
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from quotemem.bench.evaluation import score_answer_alternatives

from examples.aml_single import answer_questions, write_json
from quotemem_team import rooms, semantic
from quotemem_team.store import Store


REVISION = "461f00c3e8a1a4a3a2ed5814b729014502c4702f"
TRANSCRIPT = "data/final/Healthcare/synthetic_domain_channels_rolevariants_Healthcare.json"
TRANSCRIPT_BLOB = "8ca7208503c447f983b093eea4b775c69ec629a1"
QUESTION_BLOBS = {
    "abstention": "71d40d03fb966236306a16eccfb260b9b92a8d09",
    "knowledge_update": "24b9678dce28e0b44a5c882d0c0550fa9269d234",
    "multi_hop": "31dca0f40019f2d248741f4c8f1e9ff33c88e66e",
    "temporal": "949296e27846b433ef538df31d8a4608336e460a",
    "term_ambiguity": "d844980e9cadf2bcf9e8ca454b76eae238b94f64",
    "user_implicit": "9067c53056ea17a70e234cf66745e521705e825c",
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


def questions(root, per_type):
    for category, blob in QUESTION_BLOBS.items():
        path = root / "questions" / "Healthcare" / f"{category}.jsonl"
        rows = [json.loads(line) for line in verified(path, blob).splitlines() if line.strip()]
        for row in rows[:per_type or None]:
            asker = row["asking_user_id"]
            yield Question(row["id"], category, asker, f"Asked by {asker}: {row['question']}", row["answer"])


def chunks(channel, messages):
    entries = []
    for message in sorted(messages, key=lambda entry: (entry["timestamp"], entry["msg_node"])):
        content = " ".join(message["content"].split())
        if content:
            entries.append((message, content))
    for start in range(0, len(entries), 8):
        entries_slice = entries[start:start + 8]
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


def ingest(store, owner, transcripts):
    count = 0
    with store.transaction(write=True) as db:
        author = store.authenticate(db, WORKSPACE, owner)
        for channel, messages in transcripts.items():
            for source, assertion in chunks(channel, messages):
                evidence = store.evidence(db, author, {
                    "quote": assertion, "source": source, "scope": SCOPE, "evidence_mode": "quote",
                })
                store.publish(db, author, {"key": f"groupmem-{count:05d}", "assertion": assertion,
                                           "evidence_id": evidence["evidence_id"], "scope": SCOPE})
                count += 1
    return count


def run_arm(args, store, cases, tokens, embed):
    contexts = {}
    for case in cases:
        body = {"room_id": ROOM, "query": case.query, "shared_only": True, "max_items": 10, "budget_bytes": 65536}
        authorization = tokens[case.asker]
        vector = semantic.query_vector(store, WORKSPACE, authorization, body, embed) if embed else None
        if embed and vector is None:
            raise RuntimeError(f"Semantic recall unavailable for {case.case_id}")
        with store.transaction(write=True) as db:
            reader = store.authenticate(db, WORKSPACE, authorization)
            view = store.build(db, reader, body, semantic_query=vector)
        contexts[case.case_id] = [f"{item['source']}\n{item['assertion']}" for item in view["items"]]
    predictions = {p.case_id: p.answer for p in answer_questions(args, cases, contexts, max_tokens=160)}
    rows = []
    for case in cases:
        prediction = predictions.get(case.case_id)
        references = (case.answer, "I do not know.") if case.category == "abstention" else (case.answer,)
        f1, exact = score_answer_alternatives(prediction, references)
        rows.append({"id": case.case_id, "category": case.category, "f1": f1, "exact": exact,
                     "answered": prediction is not None})
    return {"answers": len(predictions), "mean_f1": sum(row["f1"] for row in rows) / len(rows),
            "exact": sum(row["exact"] for row in rows), "cases": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, required=True, help="Root of the pinned public repository")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--per-type", type=int, default=4, help="Use the first N questions per type, or 0 for all")
    parser.add_argument("--answer-model", default="qwen-flash")
    parser.add_argument("--answer-url", default="https://dashscope.aliyuncs.com/compatible-mode/v1")
    parser.add_argument("--semantic", action="store_true", help="Run hybrid recall in addition to keywords")
    args = parser.parse_args()
    if args.per_type < 0:
        parser.error("--per-type must be nonnegative")
    transcripts = json.loads(verified(args.dataset_dir / TRANSCRIPT, TRANSCRIPT_BLOB))
    cases = list(questions(args.dataset_dir, args.per_type))
    with ExitStack() as stack:
        directory = stack.enter_context(TemporaryDirectory(prefix="team-groupmem-"))
        store = stack.enter_context(closing(Store(Path(directory) / "authority")))
        owner = "Bearer " + store.member(WORKSPACE, "benchmark-owner", "admin")
        tokens = {user: "Bearer " + store.member(WORKSPACE, user, "member")
                  for user in sorted({case.asker for case in cases})}
        with store.transaction(write=True) as db:
            actor = store.authenticate(db, WORKSPACE, owner)
            rooms.create(db, actor, {"room_id": ROOM})
            for user in tokens:
                rooms.set_member(db, actor, ROOM, user, "member")
        records = ingest(store, owner, transcripts)
        print(f"GroupMemBench Healthcare: {len(transcripts)} channels, {records} chunks, "
              f"{len(cases)} questions from {len(tokens)} reader accounts", flush=True)
        result = {"revision": REVISION, "question_count": len(cases), "channels": len(transcripts), "chunks": records,
                  "source_messages": sum(map(len, transcripts.values())), "answer_model": args.answer_model,
                  "metric": "local_answer_token_f1_with_abstention_alternative"}
        result["keywords"] = run_arm(args, store, cases, tokens, None)
        print(f"Keyword F1 {result['keywords']['mean_f1']:.3f}", flush=True)
        if args.semantic:
            embed = stack.enter_context(semantic.open_embedder())
            if embed is None:
                raise ValueError("Set TEAM_SEMANTIC_EMBED_KEY for the hybrid arm")
            index = semantic.index_room(store, WORKSPACE, ROOM, embed)
            if index["indexed"] != records:
                raise RuntimeError("The semantic index has incomplete coverage")
            result["hybrid"] = run_arm(args, store, cases, tokens, embed)
            print(f"Hybrid F1 {result['hybrid']['mean_f1']:.3f}", flush=True)
    write_json(args.output, result)
    return int(any(result[arm]["answers"] != len(cases) for arm in ("keywords", "hybrid") if arm in result))


if __name__ == "__main__":
    raise SystemExit(main())
