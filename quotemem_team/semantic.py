"""Optional Room recall over QuoteMem embeddings and Team's authoritative heads."""

import json
import math
import os
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import batched
from struct import Struct
from time import sleep

from . import rooms


MIGRATION = """
CREATE TABLE IF NOT EXISTS room_memory_vectors(
    revision_id TEXT PRIMARY KEY REFERENCES versions(id),
    workspace TEXT NOT NULL, room_id TEXT NOT NULL, vector BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS room_memory_vectors_by_room ON room_memory_vectors(workspace,room_id);
CREATE TABLE IF NOT EXISTS context_query_vectors(
    context_id TEXT PRIMARY KEY REFERENCES contexts(id) ON DELETE CASCADE,
    vector BLOB NOT NULL
);
"""
VECTOR = Struct("<1024f")
EMBED_BATCH_SIZE = 20
INDEX_WORKERS = 2
COMPATIBLE = "compatible"
ASYMMETRIC = "model-studio-asymmetric-v1"
MODEL_STUDIO = "https://dashscope.aliyuncs.com"
EMBEDDING_MODEL = "qwen3.7-text-embedding"
STOP_WORDS = frozenset(
    "a about an and are as at be been by can could did do does for from had has have how i if in is it its "
    "my of on or she he that the their them then there these they this those to up was were what when where "
    "which who why will with would you your".split()
)
@dataclass(frozen=True)
class Query:
    vector: bytes
    space: str = COMPATIBLE


def native_vectors(transport, texts, *, query, timeout_ms, retry):
    from quotemem.providers.adapters import ProviderError

    payload = {
        "model": EMBEDDING_MODEL,
        "input": {"texts": texts},
        "parameters": {"dimension": 1024, "text_type": "query" if query else "document"},
    }
    response = transport.post("/api/v1/services/embeddings/text-embedding/text-embedding",
                              payload, timeout_ms, retry)
    try:
        entries = response["output"]["embeddings"]
        indices = [entry["text_index"] for entry in entries]
        if any(type(index) is not int for index in indices) or sorted(indices) != list(range(len(texts))):
            raise ValueError
        return [entry["embedding"] for entry in sorted(entries, key=lambda entry: entry["text_index"])]
    except (KeyError, TypeError, ValueError):
        raise ProviderError("unavailable") from None


@contextmanager
def open_embedder():
    local = os.environ.get("TEAM_LOCAL_EMBED_MODEL", "").strip()
    if local:
        # Benchmark-only path: no hosted key, local model in its own space.
        from examples.local_embed import open_local

        yield open_local(local)
        return
    key = os.environ.get("TEAM_SEMANTIC_EMBED_KEY", "").strip()
    if not key:
        yield None
        return
    import httpx
    from quotemem.core.inference import RetryPolicyV1, default_retry_policy
    from quotemem.providers.adapters import JsonTransport, ModelStudioEmbedding, ProviderError
    from quotemem.providers.config import ProviderConfig
    from quotemem.providers.contracts import EmbeddingRequest

    query_retry = RetryPolicyV1(max_attempts=1, initial_backoff_ms=0, max_backoff_ms=0,
                                multiplier=1.0, jitter_mode="none", retryable_error_classes=[])
    endpoint = os.environ.get("TEAM_SEMANTIC_EMBED_URL", ProviderConfig().model_studio_base_url)
    try:
        url = ProviderConfig(model_studio_base_url=endpoint).model_studio_base_url
    except ValueError:
        raise ValueError("Invalid TEAM_SEMANTIC_EMBED_URL") from None
    with httpx.Client(follow_redirects=False) as client:
        provider = ModelStudioEmbedding(JsonTransport(client, url, key))
        native = (JsonTransport(client, MODEL_STUDIO, key)
                  if url.rstrip("/") == MODEL_STUDIO + "/compatible-mode/v1" else None)

        def embed(texts, *, query=False, space=None):
            # Leave room for authority checks before the DSH context request expires.
            timeout = 1500 if query else 30000
            retry = query_retry if query else default_retry_policy()
            if native is not None and space != COMPATIBLE:
                values = native_vectors(native, texts, query=query, timeout_ms=timeout, retry=retry)
            else:
                response = provider.embed(EmbeddingRequest(
                    dimensions=1024, texts=texts, timeout_ms=timeout, retry_policy=retry,
                ))
                if response.resolved_model != EMBEDDING_MODEL or len(response.vectors) != len(texts):
                    raise ProviderError("unavailable")
                values = response.vectors
            vectors = []
            try:
                for vector in values:
                    if (len(vector) != 1024
                            or any(type(value) not in (int, float) for value in vector)):
                        raise ValueError
                    length = math.hypot(*vector)
                    if not math.isfinite(length) or length == 0:
                        raise ValueError
                    vectors.append(VECTOR.pack(*(value / length for value in vector)))
            except (OverflowError, TypeError, ValueError):
                raise ProviderError("unavailable") from None
            return vectors

        embed.space = ASYMMETRIC if native is not None else COMPATIBLE
        yield embed


def query_vector(store, workspace, authorization, body, embed):
    from quotemem.providers.adapters import ProviderError

    from .store import text

    room = rooms.room_id(body["room_id"])
    query = text(body.get("query"), 2000)
    preferred = getattr(embed, "space", COMPATIBLE)
    with store.transaction() as db:
        actor = store.authenticate(db, workspace, authorization)
        rooms.require_member(db, actor, room)
        lookup = "SELECT space FROM room_memory_vectors WHERE workspace=? AND room_id=? AND space=? LIMIT 1"
        ready = db.execute(lookup, (workspace, room, preferred)).fetchone()
        if ready is None and preferred != COMPATIBLE:
            ready = db.execute(lookup, (workspace, room, COMPATIBLE)).fetchone()
    if not ready:
        return None
    space = ready[0]
    try:
        options = {"space": space} if space != preferred else {}
        return Query(embed([query], query=True, **options)[0], space)
    except (ProviderError, ValueError):
        return None


def eligible(db, workspace, room, *, revisions=None):
    from .store import INACCESSIBLE_REVISIONS

    args = {"workspace": workspace, "scope": f"room:{room}"}
    batch_filter = ""
    if revisions is not None:
        args["revisions"] = json.dumps(revisions)
        batch_filter = " AND m.current IN (SELECT value FROM json_each(:revisions))"
    return db.execute(
        INACCESSIBLE_REVISIONS +
        "SELECT v.id,v.assertion FROM memories m JOIN versions v ON v.id=m.current "
        "WHERE m.workspace=:workspace AND m.scope=:scope AND v.state='confirmed' "
        "AND v.id NOT IN (SELECT id FROM invalid) "
        "AND NOT EXISTS(SELECT 1 FROM retired_task_memory r WHERE r.revision_id=v.id)" + batch_filter + " ORDER BY v.id",
        args,
    )


def index_room(store, workspace, room, embed, *, workers=INDEX_WORKERS, revisions=None):
    from quotemem.providers.adapters import ProviderError

    from .store import Problem

    room = rooms.room_id(room)
    space = getattr(embed, "space", COMPATIBLE)
    with store.transaction() as db:
        if db.execute("SELECT 1 FROM rooms WHERE workspace=? AND id=?", (workspace, room)).fetchone() is None:
            raise Problem(404, "not_found")
        where = "" if revisions is None else " AND revision_id IN (SELECT value FROM json_each(?))"
        args = (workspace, room, space) + (() if revisions is None else (json.dumps(revisions),))
        saved = {row[0] for row in db.execute(
            "SELECT revision_id FROM room_memory_vectors WHERE workspace=? AND room_id=? AND space=?" + where, args)}
        pending = [(ref, assertion) for ref, assertion in eligible(db, workspace, room, revisions=revisions)
                   if ref not in saved]

    added = 0
    offset = 0
    cooldown = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while offset < len(pending):
            batch = pending[offset:offset + EMBED_BATCH_SIZE * workers]
            texts = [assertion for _, assertion in batch]
            requests = [texts[start:start + EMBED_BATCH_SIZE] for start in range(0, len(texts), EMBED_BATCH_SIZE)]
            futures = [pool.submit(embed, request) for request in requests]
            wait(futures)
            vectors = []
            try:
                for request, future in zip(requests, futures, strict=True):
                    result = future.result()
                    if len(request) != len(result):
                        raise ProviderError("unavailable")
                    vectors.extend(result)
            except ProviderError as error:
                if error.error_class != "rate_limited" or cooldown == 4:
                    raise
                workers = max(1, workers // 2)
                sleep(2 ** (cooldown + 1))
                cooldown += 1
                continue
            cooldown = 0
            with store.transaction(write=True) as db:
                current = {row[0] for row in eligible(db, workspace, room, revisions=[ref for ref, _ in batch])}
                for (ref, _), vector in zip(batch, vectors, strict=True):
                    if ref in current:
                        added += db.execute(
                            "INSERT INTO room_memory_vectors(revision_id,workspace,room_id,vector,space) VALUES (?,?,?,?,?) "
                            "ON CONFLICT(revision_id) DO UPDATE SET vector=excluded.vector,space=excluded.space "
                            "WHERE room_memory_vectors.space<>excluded.space", (ref, workspace, room, vector, space),
                        ).rowcount
            offset += len(batch)
    with store.transaction(write=True) as db:
        current = {row[0] for row in eligible(db, workspace, room, revisions=revisions)}
        obsolete = saved - current
        db.executemany("DELETE FROM room_memory_vectors WHERE revision_id=?", [(ref,) for ref in obsolete])
        indexed = sum(row[0] in current for row in db.execute(
            "SELECT revision_id FROM room_memory_vectors WHERE workspace=? AND room_id=? AND space=?" + where, args))
    return {"eligible": len(current), "indexed": indexed, "added": added}


def follow_room(store, workspace, room, embed, *, workers=INDEX_WORKERS, interval=5):
    """Catch up from authoritative heads on startup, then follow committed Room events."""
    from . import journal

    room = rooms.room_id(room)
    cursor = None
    while True:
        with store.transaction() as db:
            through = journal.watermark(db, workspace)
            full = cursor is None or cursor < journal.floor(db, workspace)
            changes = [] if full else db.execute(
                "SELECT h.next_revision FROM workspace_events e JOIN memory_event_heads h ON h.seq=e.seq "
                "WHERE e.workspace=? AND e.scope=? AND e.seq>? AND e.seq<=? AND h.next_revision IS NOT NULL "
                "ORDER BY e.seq LIMIT 501", (workspace, f"room:{room}", cursor, through)).fetchall()
        if full or changes:
            refs = None if full or len(changes) > 500 else [row[0] for row in changes]
            result = index_room(store, workspace, room, embed, workers=workers, revisions=refs)
            yield {**result, "through": through, "mode": "full" if refs is None else "incremental"}
        cursor = through
        sleep(interval)


def _similarities(vectors, query):
    import numpy as np

    normalized = np.frombuffer(query.vector, dtype="<f4")
    matrix = np.frombuffer(b"".join(vectors), dtype="<f4")
    return np.einsum("ij,j->i", matrix.reshape(-1, normalized.size), normalized, dtype=np.float64)


def _score(query, relevance, similarity):
    lexical_weight = 0.15 if query.space == ASYMMETRIC else 0.25
    # A removal must not re-score unaffected records.
    return (1 - lexical_weight) * (similarity + 1) / 2 + lexical_weight * relevance / (relevance + 3)


def ranked_room_ids(db, arguments, query):
    """Score compact index entries. These IDs are untrusted until context_rows checks them."""
    from .memory_index import MATCHES

    hits = {row[0]: (row[1], row[2]) for row in db.execute(
        "WITH " + MATCHES + " SELECT c.id,c.relevance,m.key FROM candidates c "
        "JOIN versions v ON v.id=c.id JOIN memories m ON m.id=v.memory_id", arguments)}
    vectors = db.execute(
        "SELECT rv.revision_id,m.key,rv.vector FROM room_memory_vectors rv "
        "CROSS JOIN versions v ON v.id=rv.revision_id CROSS JOIN memories m ON m.id=v.memory_id "
        "WHERE rv.workspace=:workspace AND rv.room_id=:semantic_room AND rv.space=:semantic_space", arguments)
    positions = []
    for batch in batched(vectors, 512):
        similarities = _similarities([row[2] for row in batch], query)
        for row, similarity in zip(batch, similarities, strict=True):
            ref, key = row[0], row[1]
            relevance, _ = hits.pop(ref, (0, None))
            positions.append((-_score(query, relevance, float(similarity)), key, ref, True))
    positions.extend((-_score(query, relevance, 0.0), key, ref, False)
                     for ref, (relevance, key) in hits.items())
    positions.sort()
    return positions


def combined_order(lexical, rows, query):
    candidates = {row["revision_id"]: (-rank[0], 0.0, row) for rank, row in lexical}
    for start in range(0, len(rows), 512):
        batch = rows[start:start + 512]
        scores = _similarities([row["semantic_vector"] for row in batch], query)
        for row, similarity in zip(batch, scores, strict=True):
            ref = row["revision_id"]
            relevance = candidates[ref][0] if ref in candidates else 0
            candidates[ref] = (relevance, float(similarity), row)

    def position(value):
        relevance, similarity, row = value
        return -_score(query, relevance, similarity), row["key"], row["revision_id"]

    return [row for _, _, row in sorted(candidates.values(), key=position)]
