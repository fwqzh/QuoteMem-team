"""Version confirmation and evidence presentation over the authoritative store."""

MIGRATION = """
ALTER TABLE versions ADD COLUMN kind TEXT NOT NULL DEFAULT 'observation' CHECK(kind IN ('observation','decision'));
ALTER TABLE versions ADD COLUMN state TEXT NOT NULL DEFAULT 'confirmed' CHECK(state IN ('proposed','confirmed','withdrawn'));
ALTER TABLE versions ADD COLUMN proposed_from TEXT REFERENCES versions(id);
ALTER TABLE versions ADD COLUMN proposed_epoch INTEGER;
ALTER TABLE memories ADD COLUMN head_epoch INTEGER NOT NULL DEFAULT 0;
ALTER TABLE evidence ADD COLUMN evidence_mode TEXT NOT NULL DEFAULT 'reference'
CHECK(evidence_mode IN ('quote','reference','attestation'));
ALTER TABLE evidence ADD COLUMN source_evidence_id TEXT REFERENCES evidence(id);
CREATE INDEX copied_evidence_source ON evidence(source_evidence_id) WHERE source_evidence_id IS NOT NULL;
CREATE TRIGGER withdraw_copied_evidence AFTER UPDATE OF withdrawn ON evidence
WHEN old.withdrawn=0 AND new.withdrawn=1 BEGIN
    UPDATE evidence SET withdrawn=1 WHERE source_evidence_id=new.id AND withdrawn=0;
END;
UPDATE evidence SET evidence_mode='quote' WHERE id IN (SELECT evidence_id FROM quotemem_bindings);
DROP TRIGGER journal_memory;
ALTER TABLE memory_event_heads RENAME TO memory_event_heads_v6;
CREATE TABLE memory_event_heads(
    seq INTEGER PRIMARY KEY REFERENCES workspace_events(seq) ON DELETE CASCADE,
    key TEXT NOT NULL, previous_revision TEXT, next_revision TEXT
);
INSERT INTO memory_event_heads SELECT * FROM memory_event_heads_v6;
DROP TABLE memory_event_heads_v6;
CREATE TRIGGER journal_memory AFTER UPDATE OF current ON memories
WHEN old.current IS NOT new.current BEGIN
    INSERT INTO workspace_events(workspace,kind,scope,owner)
    VALUES(new.workspace,'memory',new.scope,new.owner);
    INSERT INTO memory_event_heads(seq,key,previous_revision,next_revision)
    VALUES(last_insert_rowid(),new.key,old.current,new.current);
    UPDATE memories SET head_epoch=head_epoch+1 WHERE id=new.id;
END;
CREATE TRIGGER confirmed_current_version BEFORE UPDATE OF current ON memories
WHEN new.current IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM versions WHERE id=new.current AND memory_id=new.id AND state='confirmed'
) BEGIN
    SELECT raise(ABORT,'current memory version must be confirmed');
END;
UPDATE context_audience SET rooms='';
"""


def evidence_mode(body):
    from .store import Problem

    mode = body.get("evidence_mode", "reference")
    if mode not in ("quote", "reference", "attestation"):
        raise Problem(422, "invalid_evidence_mode")
    return mode


def revision_acl(alias):
    return f"({alias}.state='confirmed' OR ({alias}.state='proposed' AND ({alias}.author=:owner OR :is_admin)))"


def copied_evidence_acl(alias):
    return (f"({alias}.source_evidence_id IS NULL OR {alias}.owner=:owner OR :is_admin OR EXISTS ("
            f"SELECT 1 FROM versions approved JOIN memories head ON head.current=approved.id "
            f"WHERE approved.evidence_id={alias}.id AND approved.state='confirmed' "
            "AND approved.id NOT IN (SELECT id FROM invalid)))")


def copy_private_source(db, actor, revision, scope, mode):
    from .store import Problem, Store
    from uuid import uuid4

    mem = Store.authorized_revision(db, actor, revision)
    if mem["scope"] != "private" or mem["owner"] != actor["principal"]:
        raise Problem(404, "not_found")
    source = db.execute("SELECT e.id,e.quote,e.source,v.assertion FROM versions v "
                        "JOIN evidence e ON e.id=v.evidence_id WHERE v.id=? AND e.owner=? "
                        "AND e.scope='private' AND e.source_evidence_id IS NULL",
                        (revision, actor["principal"])).fetchone()
    if source is None:
        raise Problem(404, "not_found")
    ref = uuid4().hex
    db.execute("INSERT INTO evidence(id,workspace,owner,scope,quote,source,evidence_mode,source_evidence_id) "
               "VALUES (?,?,?,?,?,?,?,?)", (ref, actor["workspace"], actor["principal"], scope,
                source["quote"] if mode == "quote" else "", source["source"] if mode != "attestation" else "",
                mode, source["id"]))
    return ref, source["assertion"]
