"""Record which shared versions the service included in context responses."""

import time

from .visibility import scoped, visible_sql


MIGRATION = """
ALTER TABLE contexts ADD COLUMN shared_only INTEGER NOT NULL DEFAULT 0 CHECK(shared_only IN (0,1));
CREATE TABLE context_deliveries(
    context_id TEXT NOT NULL, generation INTEGER NOT NULL,
    revision_id TEXT NOT NULL REFERENCES versions(id), workspace TEXT NOT NULL,
    principal TEXT NOT NULL, delivered_at REAL NOT NULL,
    PRIMARY KEY(context_id,generation,revision_id)
);
CREATE INDEX deliveries_by_revision ON context_deliveries(workspace,revision_id,principal);
"""


def record(db, actor, context_id, generation, items):
    timestamp = time.time()
    db.executemany(
        "INSERT OR IGNORE INTO context_deliveries SELECT ?,?,v.id,m.workspace,?,? FROM versions v "
        "JOIN memories m ON m.id=v.memory_id WHERE v.id=? AND m.workspace=? AND m.scope<>'private'",
        [(context_id, generation, actor["principal"], timestamp, item["revision_id"], actor["workspace"])
         for item in items if "memory_id" in item],
    )


def own_shared(db, actor, take):
    from .store import INACCESSIBLE_REVISIONS

    rows = db.execute(
        INACCESSIBLE_REVISIONS +
        "SELECT v.id AS revision_id,m.key,m.scope,v.kind,CASE "
        "WHEN v.id IN (SELECT id FROM invalid) THEN 'withdrawn' "
        "WHEN v.state='confirmed' AND m.current IS NOT v.id THEN 'superseded' ELSE v.state END AS state,"
        "CASE WHEN v.id NOT IN (SELECT id FROM invalid) THEN v.assertion END AS assertion,"
        "r.id AS receipt_id,json_extract(s.payload,'$.stage') AS receipt_stage,"
        "json_extract(s.payload,'$.reason_code') AS receipt_reason,"
        "json_extract(s.payload,'$.retry_at_ms') AS receipt_retry_at_ms "
        "FROM versions v JOIN memories m ON m.id=v.memory_id JOIN evidence e ON e.id=v.evidence_id "
        "LEFT JOIN withdrawal_receipts r ON r.workspace=m.workspace AND " + visible_sql("r") +
        " AND v.id IN (SELECT id FROM invalid) AND r.id=coalesce("
        "(SELECT id FROM withdrawal_receipts WHERE workspace=m.workspace AND target_kind='revision' AND target_id=v.id),"
        "(SELECT id FROM withdrawal_receipts WHERE workspace=m.workspace AND target_kind='evidence' "
        "AND target_id=e.id AND owner=:owner),"
        "(SELECT id FROM withdrawal_receipts WHERE workspace=m.workspace AND target_kind='evidence' "
        "AND target_id=e.source_evidence_id AND owner=:owner)) "
        "LEFT JOIN withdrawal_segments s ON s.receipt_id=r.id AND s.seq="
        "(SELECT max(seq) FROM withdrawal_segments WHERE receipt_id=r.id) "
        "WHERE m.workspace=:workspace "
        "AND v.author=:owner AND m.scope<>'private' AND " + visible_sql("m") +
        " ORDER BY v.rowid DESC LIMIT :limit",
        {**scoped(actor), "limit": take},
    )
    items = []
    for row in rows:
        item = dict(row)
        receipt_id = item.pop("receipt_id")
        stage = item.pop("receipt_stage")
        reason = item.pop("receipt_reason")
        retry_at_ms = item.pop("receipt_retry_at_ms")
        if receipt_id is not None:
            item["withdrawal_receipt"] = {"receipt_id": receipt_id, "stage": stage,
                                          "reason_code": reason, "retry_at_ms": retry_at_ms}
        items.append(item)
    return {"items": items}


def readers(db, actor, revision):
    from .store import Problem

    owner = db.execute(
        "SELECT 1 FROM versions v JOIN memories m ON m.id=v.memory_id WHERE v.id=:id AND "
        "m.workspace=:workspace AND v.author=:owner AND m.scope<>'private' AND " + visible_sql("m"),
        {**scoped(actor), "id": revision},
    ).fetchone()
    if owner is None:
        raise Problem(404, "not_found")
    rows = db.execute(
        "SELECT principal,first.context_id,first.generation,first.delivered_at FROM context_deliveries first "
        "WHERE first.workspace=:workspace AND first.revision_id=:id AND first.principal<>:owner "
        "AND first.rowid=(SELECT last.rowid FROM context_deliveries last WHERE last.workspace=first.workspace "
        "AND last.revision_id=first.revision_id AND last.principal=first.principal "
        "ORDER BY last.delivered_at DESC,last.rowid DESC LIMIT 1) ORDER BY delivered_at DESC LIMIT 100",
        {**scoped(actor), "id": revision},
    )
    return {"items": [dict(row) for row in rows]}
