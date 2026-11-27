"""Immutable, evidence-cropped publications for a specific room."""

from uuid import uuid4

from .rooms import require_room
from .store import INACCESSIBLE_REVISIONS, Problem, Store, digest, text
from .visibility import scoped, visible


SCHEMA = """
CREATE TABLE IF NOT EXISTS publications(
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, room_id TEXT NOT NULL,
    key TEXT NOT NULL, current_version_id TEXT,
    UNIQUE(workspace,room_id,key),
    FOREIGN KEY(workspace,room_id) REFERENCES rooms(workspace,id)
);
CREATE TABLE IF NOT EXISTS publication_versions(
    id TEXT PRIMARY KEY, publication_id TEXT NOT NULL REFERENCES publications(id),
    assertion TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('observation','decision')),
    state TEXT NOT NULL CHECK(state IN ('proposed','confirmed','withdrawn')),
    author TEXT NOT NULL, source_kind TEXT NOT NULL, evidence_mode TEXT NOT NULL
        CHECK(evidence_mode IN ('quote','reference','attestation')),
    evidence_ref TEXT REFERENCES evidence(id), evidence_digest TEXT NOT NULL,
    private_revision_id TEXT REFERENCES versions(id),
    source TEXT, quote TEXT, supersedes TEXT REFERENCES publication_versions(id),
    created_seq INTEGER NOT NULL,
    CHECK((evidence_mode='attestation' AND source IS NULL AND quote IS NULL)
          OR (evidence_mode='reference' AND source IS NOT NULL AND quote IS NULL)
          OR (evidence_mode='quote' AND source IS NOT NULL AND quote IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS publication_versions_parent ON publication_versions(publication_id,created_seq);
CREATE INDEX IF NOT EXISTS publication_versions_evidence ON publication_versions(evidence_ref);
CREATE TABLE IF NOT EXISTS publication_dependencies(
    child TEXT NOT NULL REFERENCES publication_versions(id),
    parent TEXT NOT NULL REFERENCES publication_versions(id),
    PRIMARY KEY(child,parent)
);
CREATE INDEX IF NOT EXISTS publication_dependencies_parent ON publication_dependencies(parent);
"""


UNAVAILABLE = INACCESSIBLE_REVISIONS + """, invalid_legacy_snapshots(id) AS (
    SELECT id FROM invalid
    UNION
    SELECT r.revision_id FROM retired_task_memory r
    JOIN version_task_origins o ON o.revision_id=r.revision_id WHERE o.workspace=:workspace
    UNION
    SELECT d.child FROM version_dependencies d JOIN invalid_legacy_snapshots p ON p.id=d.parent
), unavailable_publications(id) AS (
    SELECT v.id FROM publication_versions v JOIN publications p ON p.id=v.publication_id
    LEFT JOIN legacy_room_versions l ON l.publication_version_id=v.id
    LEFT JOIN evidence e ON e.id=v.evidence_ref
    WHERE p.workspace=:workspace AND
        (v.state='withdrawn' OR e.withdrawn=1 OR l.version_id IN (SELECT id FROM invalid_legacy_snapshots))
    UNION
    SELECT d.child FROM publication_dependencies d JOIN unavailable_publications u ON u.id=d.parent
)
"""


ROWS = UNAVAILABLE + """
SELECT v.*,p.workspace,p.room_id,p.key,p.current_version_id,r.name AS room_name,r.kind AS room_kind,
       legacy.version_id AS legacy_revision,lesson.applicability,lesson.limitations
FROM publication_versions v JOIN publications p ON p.id=v.publication_id
JOIN rooms r ON r.id=p.room_id
LEFT JOIN legacy_room_versions legacy ON legacy.publication_version_id=v.id
LEFT JOIN lesson_specs lesson ON lesson.revision_id=legacy.version_id
WHERE p.workspace=:workspace AND v.id NOT IN (SELECT id FROM unavailable_publications) AND
""" + visible("v", publication="p")


def public_version(row):
    keys = ("publication_id", "room_id", "key", "assertion", "kind", "state", "author",
            "source_kind", "evidence_mode", "evidence_digest")
    result = {key: row[key] for key in keys}
    result["version_id"] = row["id"]
    if row["source"] is not None:
        result["source"] = row["source"]
    if row["quote"] is not None:
        result["quote"] = row["quote"]
    return result


def author_view(db, actor, row):
    result = public_version(row)
    if row["private_revision_id"] is not None and row["author"] == actor["principal"]:
        current = db.execute(
            "SELECT head.assertion FROM versions base JOIN memories m ON m.id=base.memory_id "
            "JOIN versions head ON head.id=m.current WHERE base.id=? AND m.workspace=? "
            "AND m.scope='private' AND m.owner=?",
            (row["private_revision_id"], actor["workspace"], actor["principal"]),
        ).fetchone()
        result["private_diverged"] = current is None or current["assertion"] != row["assertion"]
    return result


def version(db, actor, ref):
    row = db.execute(ROWS + " AND v.id=:ref", {**scoped(actor), "ref": ref}).fetchone()
    if row is None:
        raise Problem(404, "not_found")
    return row


def read(db, actor, ref):
    row = db.execute(ROWS + " AND p.id=:ref AND p.current_version_id=v.id",
                     {**scoped(actor), "ref": ref}).fetchone()
    if row is None:
        row = version(db, actor, ref)
    return author_view(db, actor, row)


def history(db, actor, ref):
    rows = db.execute(
        ROWS + " AND p.id=:ref ORDER BY v.created_seq DESC,v.id LIMIT 100",
        {**scoped(actor), "ref": ref},
    ).fetchall()
    if not rows:
        raise Problem(404, "not_found")
    return {"items": [author_view(db, actor, row) for row in rows]}


def current_items(db, actor):
    rows = db.execute(ROWS + " AND v.state='confirmed' AND p.current_version_id=v.id", scoped(actor))
    for row in rows:
        item = {"revision_id": row["id"], **public_version(row)}
        if row["legacy_revision"] is not None:
            item["memory_id"] = row["publication_id"]
            item["evidence_id"] = row["evidence_ref"]
            if row["applicability"] is not None:
                item["lesson"] = {"applicability": row["applicability"], "limitations": row["limitations"]}
        yield item, (row["room_name"] == "team" and row["room_kind"] == "team")


def private_source(db, actor, ref):
    memory = Store.authorized_revision(db, actor, ref)
    if memory["scope"] != "private" or memory["owner"] != actor["principal"]:
        raise Problem(403, "resale_denied")
    return db.execute("SELECT evidence_id,assertion FROM versions WHERE id=?", (ref,)).fetchone()


def event(db, workspace, room, *, kind="publication"):
    return db.execute(
        "INSERT INTO workspace_events(workspace,kind,scope,owner) VALUES (?,?,'room',?)",
        (workspace, kind, room),
    ).lastrowid


def snapshot_evidence(db, actor, body, mode):
    evidence_id = body.get("evidence_ref")
    upstream = body.get("source_publication_version_id")
    if (evidence_id is not None or upstream is not None) and ("source" in body or "quote" in body):
        raise Problem(422, "ambiguous_publication_source")
    if upstream is not None:
        if evidence_id is not None:
            raise Problem(422, "ambiguous_publication_source")
        source = version(db, actor, text(upstream, 64))
        if source["author"] != actor["principal"]:
            raise Problem(403, "resale_denied")
        quote, locator, source_kind = source["quote"], source["source"], source["source_kind"]
    elif evidence_id is not None:
        evidence_id = text(evidence_id, 64)
        proof = Store.read_evidence(db, actor, evidence_id)
        owner = db.execute("SELECT owner FROM evidence WHERE id=?", (evidence_id,)).fetchone()[0]
        if owner != actor["principal"]:
            raise Problem(403, "resale_denied")
        quote, locator = proof["quote"], proof["source"]
        source_kind = "quotemem" if proof["provenance"]["status"] == "verified" else "text"
    else:
        quote, locator, source_kind = None, None, "text"
        if mode != "attestation" and "source" in body:
            locator = text(body["source"], 1024)
        if mode == "quote" and "quote" in body:
            quote = text(body["quote"], 4000)

    if mode == "attestation":
        return evidence_id, upstream, "attestation", None, None
    if locator is None or (mode == "quote" and quote is None):
        raise Problem(422, "publication_source_required")
    if mode == "reference":
        return evidence_id, upstream, source_kind, locator, None
    excerpt = text(body["excerpt"], 4000) if "excerpt" in body else quote
    if excerpt not in quote:
        raise Problem(422, "excerpt_not_in_source")
    return evidence_id, upstream, source_kind, locator, excerpt


def publish(db, actor, body):
    room = require_room(db, actor, text(body.get("room_id"), 64))["room_id"]
    key = text(body.get("key"), 120)
    private_ref = body.get("source_revision_id")
    source_body = body
    if private_ref is not None:
        if "evidence_ref" in body or "source_publication_version_id" in body:
            raise Problem(422, "ambiguous_publication_source")
        private_ref = text(private_ref, 64)
        found = private_source(db, actor, private_ref)
        source_body = {**body, "evidence_ref": found["evidence_id"]}
        assertion = text(body.get("assertion", found["assertion"]), 4000)
    else:
        assertion = text(body.get("assertion"), 4000)
    kind = body.get("kind", "observation")
    mode = body.get("evidence_mode", "reference")
    if kind not in ("observation", "decision") or mode not in ("quote", "reference", "attestation"):
        raise Problem(422, "invalid_publication")
    evidence_ref, upstream, source_kind, locator, quote = snapshot_evidence(db, actor, source_body, mode)

    dependencies = body.get("depends_on", [])
    if not isinstance(dependencies, list) or len(dependencies) > 32:
        raise Problem(422, "invalid_dependencies")
    parents = {text(parent, 64) for parent in dependencies}
    for parent in parents:
        dependency = version(db, actor, parent)
        if dependency["room_id"] != room or dependency["state"] != "confirmed":
            raise Problem(409, "publication_dependency_unavailable")
    if upstream is not None:
        if version(db, actor, upstream)["state"] != "confirmed":
            raise Problem(409, "publication_dependency_unavailable")
        parents.add(upstream)

    workspace = actor["workspace"]
    publication = db.execute(
        "SELECT id,current_version_id FROM publications WHERE workspace=? AND room_id=? AND key=?",
        (workspace, room, key),
    ).fetchone()
    previous = publication["current_version_id"] if publication else None
    if previous is not None and db.execute(
        UNAVAILABLE + "SELECT 1 FROM unavailable_publications WHERE id=:previous",
        {"workspace": workspace, "previous": previous},
    ).fetchone():
        retire(db, previous)
        previous = None
    if body.get("expected_version_id") != previous:
        raise Problem(409, "publication_version_conflict")
    publication_id, ref = publication["id"] if publication else uuid4().hex, uuid4().hex
    if publication is None:
        db.execute("INSERT INTO publications VALUES (?,?,?,?,NULL)", (publication_id, workspace, room, key))
    sequence = event(db, workspace, room, kind="publication_proposed")
    db.execute(
        "INSERT INTO publication_versions VALUES (?,?,?,?,'proposed',?,?,?,?,?,?,?,?,?,?)",
        (ref, publication_id, assertion, kind, actor["principal"], source_kind, mode, evidence_ref,
         digest({"source": locator, "quote": quote}), private_ref, locator, quote, previous, sequence),
    )
    db.executemany("INSERT INTO publication_dependencies VALUES (?,?)",
                   [(ref, parent) for parent in sorted(parents)])
    return public_version(version(db, actor, ref))


def retire(db, ref, *, covered_room=None):
    affected = db.execute(
        "WITH RECURSIVE retired(id) AS (SELECT ? UNION "
        "SELECT d.child FROM publication_dependencies d JOIN retired r ON r.id=d.parent) "
        "SELECT v.id,p.id AS publication_id,p.workspace,p.room_id FROM retired r "
        "JOIN publication_versions v ON v.id=r.id JOIN publications p ON p.id=v.publication_id "
        "WHERE v.state<>'withdrawn'",
        (ref,),
    ).fetchall()
    for row in affected:
        db.execute("UPDATE publication_versions SET state='withdrawn' WHERE id=?", (row["id"],))
        db.execute("UPDATE publications SET current_version_id=NULL WHERE id=? AND current_version_id=?",
                   (row["publication_id"], row["id"]))
    for workspace, room in sorted({(row["workspace"], row["room_id"]) for row in affected}):
        if room != covered_room:
            event(db, workspace, room)


def manage(db, actor, ref, *, confirm, by_publication=False):
    # Maintainers can act on proposed versions when given their IDs. The
    # ordinary read predicate still hides other authors' pending content.
    row = db.execute(
        "SELECT v.*,p.workspace,p.room_id,p.key,p.current_version_id,m.role "
        "FROM publication_versions v JOIN publications p ON p.id=v.publication_id "
        "JOIN room_members m ON m.workspace=p.workspace AND m.room_id=p.room_id "
        "WHERE p.workspace=? AND m.principal=? "
        "AND (v.id=? OR (? AND p.id=? AND p.current_version_id=v.id)) AND v.state<>'withdrawn' "
        "AND (v.author=? OR m.role='maintainer')",
        (actor["workspace"], actor["principal"], ref, by_publication, ref, actor["principal"]),
    ).fetchone()
    if row is None:
        raise Problem(404, "not_found")
    ref = row["id"]
    if not confirm:
        retire(db, ref)
        return {"version_id": ref, "state": "withdrawn"}
    if row["state"] == "confirmed":
        return public_version(version(db, actor, ref))
    if db.execute(UNAVAILABLE + "SELECT 1 FROM unavailable_publications WHERE id=:ref",
                  {"workspace": actor["workspace"], "ref": ref}).fetchone():
        raise Problem(404, "not_found")
    previous = row["current_version_id"]
    if row["supersedes"] != previous:
        raise Problem(409, "publication_version_conflict")
    if previous is not None:
        retire(db, previous)
        state = db.execute("SELECT state FROM publication_versions WHERE id=?", (ref,)).fetchone()[0]
        if state != "proposed":
            raise Problem(409, "publication_dependency_unavailable")
    db.execute("UPDATE publication_versions SET state='confirmed' WHERE id=?", (ref,))
    db.execute("UPDATE publications SET current_version_id=? WHERE id=?", (ref, row["publication_id"]))
    event(db, row["workspace"], row["room_id"])
    return public_version(version(db, actor, ref))
