"""Move the legacy team audience into the default room without rewriting task lineage."""

from .migrations import apply_statements
from .journal import watermark
from .publications import event, retire
from .store import INVALID_REVISIONS, digest


SCHEMA = """
CREATE TABLE legacy_room_versions(
    version_id TEXT PRIMARY KEY REFERENCES versions(id),
    publication_version_id TEXT NOT NULL UNIQUE REFERENCES publication_versions(id)
);
"""


TEAM_SOURCE = """
SELECT m.id AS memory_id,m.workspace,m.key,r.id AS room_id,v.id AS revision_id,
       v.assertion,v.author,e.id AS evidence_id,e.quote,e.source,
       EXISTS (SELECT 1 FROM quotemem_bindings b WHERE b.evidence_id=e.id) AS verified
FROM memories m JOIN versions v ON v.id=m.current
JOIN evidence e ON e.id=v.evidence_id
JOIN rooms r ON r.workspace=m.workspace AND r.name='team' AND r.kind='team'
WHERE m.scope='team'
"""


def copy_version(db, row, *, covered_by_memory_event=False):
    existing = db.execute(
        "SELECT id,current_version_id FROM publications WHERE workspace=? AND room_id=? AND key=?",
        (row["workspace"], row["room_id"], row["key"]),
    ).fetchone()
    publication = existing["id"] if existing else row["memory_id"]
    previous = existing["current_version_id"] if existing else None
    if existing:
        # A fresh room publication owns the key once an author has used the
        # room API. A task output must not replace an explicitly curated head.
        native = db.execute(
            "SELECT 1 FROM publication_versions v LEFT JOIN legacy_room_versions l "
            "ON l.publication_version_id=v.id WHERE v.publication_id=? AND l.version_id IS NULL",
            (publication,),
        ).fetchone()
        if native:
            return
    else:
        db.execute("INSERT INTO publications VALUES (?,?,?,?,NULL)",
                   (publication, row["workspace"], row["room_id"], row["key"]))
    if db.execute("SELECT 1 FROM legacy_room_versions WHERE version_id=?",
                  (row["revision_id"],)).fetchone():
        return
    if previous:
        retire(db, previous, covered_room=row["room_id"] if covered_by_memory_event else None)
    if covered_by_memory_event:
        sequence = watermark(db, row["workspace"])
    else:
        sequence = event(db, row["workspace"], row["room_id"])
    snapshot = {"source": row["source"], "quote": row["quote"]}
    revision = row["revision_id"]
    db.execute(
        "INSERT INTO publication_versions "
        "(id,publication_id,assertion,kind,state,author,source_kind,evidence_mode,"
        "evidence_ref,evidence_digest,source,quote,supersedes,created_seq) "
        "VALUES (?,?,?,'observation','confirmed',?,?,'quote',?,?,?,?,?,?)",
        (revision, publication, row["assertion"], row["author"],
         "quotemem" if row["verified"] else "text", row["evidence_id"], digest(snapshot),
         snapshot["source"], snapshot["quote"], previous, sequence),
    )
    db.execute("INSERT INTO legacy_room_versions VALUES (?,?)", (revision, revision))
    db.execute("UPDATE publications SET current_version_id=? WHERE id=?", (revision, publication))


def copy_dependencies(db, child):
    db.execute(
        "INSERT OR IGNORE INTO publication_dependencies "
        "SELECT c.publication_version_id,p.publication_version_id FROM version_dependencies d "
        "JOIN legacy_room_versions c ON c.version_id=d.child "
        "JOIN legacy_room_versions p ON p.version_id=d.parent "
        "WHERE c.version_id=?",
        (child,),
    )


def project_team_write(db, actor, revision):
    """Reproduce an already shared legacy version for replay and benchmarks."""
    row = db.execute(
        TEAM_SOURCE + " AND m.workspace=? AND v.id=? AND EXISTS "
        "(SELECT 1 FROM room_members member WHERE member.room_id=r.id AND member.principal=?)",
        (actor["workspace"], revision, actor["principal"]),
    ).fetchone()
    if row:
        copy_version(db, row, covered_by_memory_event=True)
        copy_dependencies(db, revision)


def upgrade(db):
    apply_statements(db, SCHEMA)
    for workspace, in db.execute("SELECT workspace FROM rooms WHERE name='team' AND kind='team'"):
        rows = db.execute(
            INVALID_REVISIONS + TEAM_SOURCE
            + " AND m.workspace=:workspace AND v.id NOT IN (SELECT id FROM invalid)",
            {"workspace": workspace},
        ).fetchall()
        for row in rows:
            copy_version(db, row)
        for row in rows:
            copy_dependencies(db, row["revision_id"])
    # A v6 context may have cached a different representation for the same
    # revision ID. Require rebuilding instead of patching that representation.
    db.execute("INSERT INTO context_expiry SELECT id,0 FROM contexts WHERE true "
               "ON CONFLICT(id) DO UPDATE SET expires_at=0")
