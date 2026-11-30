"""Optional Room recall over QuoteMem embeddings and Team's authoritative heads."""

import math
import os
from contextlib import contextmanager
from struct import Struct

import httpx
from quotemem.core.inference import RetryPolicyV1, default_retry_policy
from quotemem.providers.adapters import JsonTransport, ModelStudioEmbedding, ProviderError
from quotemem.providers.config import ProviderConfig
from quotemem.providers.contracts import EmbeddingRequest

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
QUERY_RETRY = RetryPolicyV1(max_attempts=1, initial_backoff_ms=0, max_backoff_ms=0,
                            multiplier=1.0, jitter_mode="none", retryable_error_classes=[])


@contextmanager
def open_embedder():
    key = os.environ.get("TEAM_SEMANTIC_EMBED_KEY", "").strip()
    if not key:
        yield None
        return
    endpoint = os.environ.get("TEAM_SEMANTIC_EMBED_URL", ProviderConfig().model_studio_base_url)
    try:
        url = ProviderConfig(model_studio_base_url=endpoint).model_studio_base_url
    except ValueError:
        raise ValueError("Invalid TEAM_SEMANTIC_EMBED_URL") from None
    with httpx.Client(follow_redirects=False) as client:
        provider = ModelStudioEmbedding(JsonTransport(client, url, key))

        def embed(texts, *, query=False):
            response = provider.embed(EmbeddingRequest(
                # Leave room for authority checks before the DSH context request expires.
                dimensions=1024, texts=texts, timeout_ms=1500 if query else 30000,
                retry_policy=QUERY_RETRY if query else default_retry_policy(),
            ))
            if response.resolved_model != "qwen3.7-text-embedding" or len(response.vectors) != len(texts):
                raise ProviderError("unavailable")
            vectors = []
            for vector in response.vectors:
                length = math.hypot(*vector)
                vectors.append(VECTOR.pack(*(value / length for value in vector)))
            return vectors

        yield embed


def query_vector(store, workspace, authorization, body, embed):
    from .store import text

    room = rooms.room_id(body["room_id"])
    query = text(body.get("query"), 2000)
    with store.transaction() as db:
        actor = store.authenticate(db, workspace, authorization)
        rooms.require_member(db, actor, room)
        ready = db.execute("SELECT 1 FROM room_memory_vectors WHERE workspace=? AND room_id=? LIMIT 1",
                           (workspace, room)).fetchone()
    if not ready:
        return None
    try:
        return embed([query], query=True)[0]
    except (ProviderError, ValueError):
        return None


def eligible(db, workspace, room):
    from .store import INACCESSIBLE_REVISIONS

    return db.execute(
        INACCESSIBLE_REVISIONS +
        "SELECT v.id,v.assertion FROM memories m JOIN versions v ON v.id=m.current "
        "WHERE m.workspace=:workspace AND m.scope=:scope AND v.state='confirmed' "
        "AND v.id NOT IN (SELECT id FROM invalid) "
        "AND NOT EXISTS(SELECT 1 FROM retired_task_memory r WHERE r.revision_id=v.id) ORDER BY v.id",
        {"workspace": workspace, "scope": f"room:{room}"},
    )


def index_room(store, workspace, room, embed):
    from .store import Problem

    room = rooms.room_id(room)
    with store.transaction() as db:
        if db.execute("SELECT 1 FROM rooms WHERE workspace=? AND id=?", (workspace, room)).fetchone() is None:
            raise Problem(404, "not_found")
        saved = {row[0] for row in db.execute(
            "SELECT revision_id FROM room_memory_vectors WHERE workspace=? AND room_id=?", (workspace, room))}
        pending = [(ref, assertion) for ref, assertion in eligible(db, workspace, room) if ref not in saved]

    added = 0
    for offset in range(0, len(pending), 20):
        batch = pending[offset:offset + 20]
        vectors = embed([assertion for _, assertion in batch])
        with store.transaction(write=True) as db:
            current = {row[0] for row in eligible(db, workspace, room)}
            for (ref, _), vector in zip(batch, vectors, strict=True):
                if ref in current:
                    added += db.execute("INSERT OR IGNORE INTO room_memory_vectors VALUES (?,?,?,?)",
                                        (ref, workspace, room, vector)).rowcount
    with store.transaction(write=True) as db:
        current = {row[0] for row in eligible(db, workspace, room)}
        obsolete = saved - current
        db.executemany("DELETE FROM room_memory_vectors WHERE revision_id=?", [(ref,) for ref in obsolete])
        indexed = sum(row[0] in current for row in db.execute(
            "SELECT revision_id FROM room_memory_vectors WHERE workspace=? AND room_id=?", (workspace, room)))
    return {"eligible": len(current), "indexed": indexed, "added": added}


def combined_order(lexical, rows, query):
    normalized = VECTOR.unpack(query)
    candidates = {row["revision_id"]: (-rank[0], 0.0, row) for rank, row in lexical}
    for row in rows:
        ref = row["revision_id"]
        relevance = candidates[ref][0] if ref in candidates else 0
        similarity = math.fsum(left * right for left, right in zip(normalized, VECTOR.unpack(row["semantic_vector"])))
        candidates[ref] = (relevance, similarity, row)

    def position(value):
        relevance, similarity, row = value
        # A removal must not re-score unaffected records.
        score = 0.75 * (similarity + 1) / 2 + 0.25 * relevance / (relevance + 3)
        return -score, row["key"], row["revision_id"]

    return [row for _, _, row in sorted(candidates.values(), key=position)]
