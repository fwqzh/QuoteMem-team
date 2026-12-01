"""Retrieval recall on EverMemBench-Dynamic without an answer model.

Builds a Team Room from one topic's dialogue, retrieves the top ten chunks for
each question, and compares message-level evidence recall with a BM25 baseline.
The reference evidence in ``R`` is the gold message set; no LLM judge is used.
"""

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

from quotemem_team import rooms, semantic
from quotemem_team.store import Store, digest

ROOM = "evermem"
SCOPE = f"room:{ROOM}"


def parse_indices(value):
    result = set()
    for part in re.split(r",\s*", value.strip()):
        if not part:
            continue
        if "-" in part:
            start, end = part.split("-", 1)
            result.update(range(int(start), int(end) + 1))
        else:
            result.add(int(part))
    return result


def message_id(date, group, index):
    return f"{date}|{group}|{index}"


def build_chunks(dialogue, size=4):
    chunks = []
    for row in dialogue:
        date = row["date"]
        for group, messages in (row.get("dialogues") or {}).items():
            if not messages:
                continue
            ordered = sorted(messages, key=lambda message: message["message_index"])
            for start in range(0, len(ordered), size):
                batch = ordered[start:start + size]
                lines = [f"{message['time']} {message['speaker']}: {message['dialogue']}"
                         for message in batch]
                assertion = (f"[EverMemBench] {date} / {group}\n" + "\n".join(lines))[:4000]
                source = f"evermem:{date}:{group}:{batch[0]['message_index']}-{batch[-1]['message_index']}"
                ids = [message_id(date, group, message["message_index"]) for message in batch]
                chunks.append((source, assertion, ids))
    return chunks


def gold_ids(question):
    result = set()
    for reference in question.get("R") or []:
        for index in parse_indices(reference["message_index"]):
            result.add(message_id(reference["date"], reference["group"], index))
    return result


def ingest(store, owner, chunks):
    with store.transaction(write=True) as db:
        actor = store.authenticate(db, "evermem", f"Bearer {owner}")
        if db.execute("SELECT 1 FROM rooms WHERE workspace='evermem' AND id=?", (ROOM,)).fetchone() is None:
            rooms.create(db, actor, {"room_id": ROOM})
        for count, (source, assertion, _) in enumerate(chunks):
            evidence = store.evidence(db, actor, {
                "quote": assertion, "source": source, "scope": SCOPE, "evidence_mode": "quote"})
            store.publish(db, actor, {"key": f"evermem-{count:06d}", "assertion": assertion,
                                      "evidence_id": evidence["evidence_id"], "scope": SCOPE})
    return len(chunks)


def recall_metrics(retrieved, gold):
    if not gold:
        return None
    overlap = len(gold & retrieved)
    return {"recall": overlap / len(gold), "any": bool(overlap), "all": gold <= retrieved}


def aggregate(rows):
    rows = [row for row in rows if row is not None]
    if not rows:
        return {"questions": 0}
    return {"questions": len(rows),
            "recall@10": sum(row["recall"] for row in rows) / len(rows),
            "any@10": sum(row["any"] for row in rows) / len(rows),
            "all@10": sum(row["all"] for row in rows) / len(rows)}


def category(question):
    parts = question["id"].split("_")
    return parts[1] if len(parts) > 1 else "unknown"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dialogue", type=Path, required=True)
    parser.add_argument("--qa", type=Path, required=True)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--limit", type=int, default=0, help="Evaluate the first N questions; 0 means all")
    parser.add_argument("--chunk-size", type=int, default=4)
    args = parser.parse_args()

    dialogue = json.loads(args.dialogue.read_text())
    questions = json.loads(args.qa.read_text())
    if args.limit:
        questions = questions[:args.limit]
    chunks = build_chunks(dialogue, args.chunk_size)
    source_to_ids = {source: ids for source, _, ids in chunks}
    messages = []
    for row in dialogue:
        for group, entries in (row.get("dialogues") or {}).items():
            for message in entries or []:
                messages.append((message_id(row["date"], group, message["message_index"]),
                                 f"{row['date']} {group} {message['speaker']} {message['dialogue']}"))
    from rank_bm25 import BM25Okapi

    tokenize = lambda value: re.findall(r"[a-z0-9_]+", value.lower())
    index = BM25Okapi([tokenize(text) for _, text in messages])
    id_by_position = [identifier for identifier, _ in messages]
    chunk_index = BM25Okapi([tokenize(assertion) for _, assertion, _ in chunks])
    chunk_ids = [ids for _, _, ids in chunks]

    store = Store(args.state_dir / "authority")
    owner = store.member("evermem", "benchmark-owner", "admin")
    with store.transaction() as db:
        actor = store.authenticate(db, "evermem", f"Bearer {owner}")
        count = db.execute("SELECT count(*) FROM memories WHERE workspace='evermem' AND scope=?", (SCOPE,)).fetchone()[0]
    if count == 0:
        print(f"ingesting {len(chunks)} chunks", flush=True)
        ingest(store, owner, chunks)
    with semantic.open_embedder() as embed:
        if embed is None:
            raise SystemExit("Set TEAM_SEMANTIC_EMBED_KEY for the Team arm")
        print("index", semantic.index_room(store, "evermem", ROOM, embed, workers=2), flush=True)
        team_rows = defaultdict(list)
        bm25_rows = defaultdict(list)
        chunk_rows = defaultdict(list)
        for question in questions:
            gold = gold_ids(question)
            if not gold:
                continue
            scores = index.get_scores(tokenize(question["Q"]))
            positions = sorted(range(len(scores)), key=scores.__getitem__, reverse=True)[:10]
            bm25_rows[category(question)].append(
                recall_metrics({id_by_position[position] for position in positions}, gold))
            chunk_scores = chunk_index.get_scores(tokenize(question["Q"]))
            chunk_positions = sorted(range(len(chunk_scores)), key=chunk_scores.__getitem__, reverse=True)[:10]
            chunk_ids_found = set()
            for position in chunk_positions:
                chunk_ids_found.update(chunk_ids[position])
            chunk_rows[category(question)].append(recall_metrics(chunk_ids_found, gold))
            body = {"room_id": ROOM, "query": question["Q"], "shared_only": True,
                    "max_items": 10, "budget_bytes": 65536}
            authorization = f"Bearer {owner}"
            vector = semantic.query_vector(store, "evermem", authorization, body, embed)
            with store.transaction(write=True) as db:
                actor = store.authenticate(db, "evermem", authorization)
                view = store.build(db, actor, body, semantic_query=vector)
            retrieved = set()
            for item in view["items"]:
                retrieved.update(source_to_ids.get(item.get("source"), []))
            team_rows[category(question)].append(recall_metrics(retrieved, gold))
    store.close()
    report = {"questions": len(questions), "chunks": len(chunks), "messages": len(messages),
              "bm25_messages": {name: aggregate(rows) for name, rows in sorted(bm25_rows.items())},
              "bm25_chunks": {name: aggregate(rows) for name, rows in sorted(chunk_rows.items())},
              "team": {name: aggregate(rows) for name, rows in sorted(team_rows.items())}}
    report["bm25_messages"]["all"] = aggregate([row for rows in bm25_rows.values() for row in rows])
    report["bm25_chunks"]["all"] = aggregate([row for rows in chunk_rows.values() for row in rows])
    report["team"]["all"] = aggregate([row for rows in team_rows.values() for row in rows])
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
