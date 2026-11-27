"""Evidence provenance and journal coverage over the room publication graph."""


AFFECTED_PUBLICATIONS = """
WITH RECURSIVE affected(id) AS (
    SELECT v.id FROM publication_versions v WHERE v.evidence_ref=new.id AND (
        (old.withdrawn=0 AND new.withdrawn=1)
        OR (old.scope<>new.scope AND new.scope='private' AND EXISTS (
            SELECT 1 FROM legacy_room_versions legacy WHERE legacy.publication_version_id=v.id
        ))
    )
    UNION
    SELECT d.child FROM publication_dependencies d JOIN affected a ON a.id=d.parent
)
SELECT id FROM affected
"""

ALREADY_UNAVAILABLE = """
WITH RECURSIVE affected(id) AS (
    SELECT v.id FROM publication_versions v JOIN evidence e ON e.id=v.evidence_ref
    LEFT JOIN legacy_room_versions legacy ON legacy.publication_version_id=v.id
    WHERE e.withdrawn=1 OR (legacy.version_id IS NOT NULL AND e.scope<>'team')
    UNION
    SELECT d.child FROM publication_dependencies d JOIN affected a ON a.id=d.parent
)
SELECT id FROM affected
"""


SCHEMA = f"""
CREATE TABLE evidence_provenance(
    evidence_id TEXT PRIMARY KEY REFERENCES evidence(id),
    provenance TEXT NOT NULL CHECK(provenance IN ('declared','verified'))
);
INSERT INTO evidence_provenance
SELECT e.id,CASE WHEN b.evidence_id IS NULL THEN 'declared' ELSE 'verified' END
FROM evidence e LEFT JOIN quotemem_bindings b ON b.evidence_id=e.id;
CREATE TRIGGER evidence_provenance_create AFTER INSERT ON evidence BEGIN
    INSERT INTO evidence_provenance VALUES (new.id,'declared');
END;
CREATE TRIGGER evidence_provenance_verify AFTER INSERT ON quotemem_bindings BEGIN
    UPDATE evidence_provenance SET provenance='verified' WHERE evidence_id=new.evidence_id;
END;
CREATE TABLE evidence_event_sources(
    seq INTEGER PRIMARY KEY REFERENCES workspace_events(seq) ON DELETE CASCADE,
    evidence_id TEXT NOT NULL,
    narrowing INTEGER NOT NULL CHECK(narrowing IN (0,1))
);
CREATE TABLE evidence_event_rooms(
    seq INTEGER NOT NULL REFERENCES evidence_event_sources(seq) ON DELETE CASCADE,
    room_id TEXT NOT NULL REFERENCES rooms(id),
    PRIMARY KEY(seq,room_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS problem_proposal_evidence ON problem_proposals(workspace,evidence_id);
UPDATE publications SET current_version_id=NULL WHERE current_version_id IN ({ALREADY_UNAVAILABLE});
UPDATE publication_versions SET state='withdrawn' WHERE state<>'withdrawn' AND id IN ({ALREADY_UNAVAILABLE});

DROP TRIGGER IF EXISTS journal_withdrawal;
DROP TRIGGER IF EXISTS journal_evidence_restricted;
CREATE TRIGGER journal_evidence_change AFTER UPDATE OF withdrawn,scope ON evidence
WHEN old.withdrawn<>new.withdrawn OR old.scope<>new.scope BEGIN
    INSERT INTO workspace_events(workspace,kind,scope,owner)
    VALUES(new.workspace,'evidence',old.scope,new.owner);
    INSERT INTO evidence_event_sources VALUES (
        last_insert_rowid(),new.id,
        old.withdrawn=0 AND (new.withdrawn=1 OR new.scope='private')
    );
    INSERT OR IGNORE INTO evidence_event_rooms
    SELECT last_insert_rowid(),p.room_id
    FROM publications p JOIN publication_versions v ON v.publication_id=p.id
    WHERE v.state<>'withdrawn' AND v.id IN ({AFFECTED_PUBLICATIONS});
    UPDATE publications SET current_version_id=NULL
        WHERE current_version_id IN ({AFFECTED_PUBLICATIONS});
    UPDATE publication_versions SET state='withdrawn'
        WHERE state<>'withdrawn' AND id IN ({AFFECTED_PUBLICATIONS});
END;
"""
