"""Workspace audiences and visibility over task and artifact provenance."""


def role_scope(actor):
    return f"role:{actor['role']}"


def scoped(actor):
    return {"workspace": actor["workspace"], "owner": actor["principal"],
            "role_scope": role_scope(actor), "is_admin": actor["role"] == "admin"}


def visible(alias, *, scope=":role_scope", owner=":owner", private="1", publication=None,
            legacy=False, owner_only=False):
    """Return the SQL audience predicate for a reader or a derived record."""
    if publication is not None:
        return (
            "(EXISTS (SELECT 1 FROM room_members audience "
            f"WHERE audience.workspace={publication}.workspace AND audience.room_id={publication}.room_id "
            f"AND audience.principal=:owner) AND {alias}.state<>'withdrawn' "
            f"AND ({alias}.state='confirmed' OR {alias}.author=:owner OR :is_admin))"
        )
    if owner_only:
        return f"{alias}.owner={owner}"
    if legacy:
        return (
            f"(({alias}.scope='private' AND {alias}.owner={owner}) OR "
            f"(({alias}.scope='team' OR {alias}.scope={scope}) AND EXISTS ("
            "SELECT 1 FROM rooms room JOIN room_members member ON member.room_id=room.id "
            f"WHERE room.workspace={alias}.workspace AND room.name='team' AND room.kind='team' "
            f"AND member.principal={owner})))"
        )
    return (f"({alias}.scope='team' OR ({alias}.scope={scope} AND {alias}.scope<>'private') "
            f"OR ({alias}.scope='private' AND {alias}.owner={owner} AND ({private})))")


def permits_derivation(target_scope, source_scope):
    return source_scope == "team" or target_scope == source_scope


BLOCKED_TASKS = """
WITH RECURSIVE blocked_tasks(id) AS (
    SELECT p.task_id FROM problem_proposals p JOIN evidence e ON e.id=p.evidence_id
    WHERE p.workspace=:workspace AND p.task_id IS NOT NULL AND (e.withdrawn=1 OR e.scope<>'team')
    UNION
    SELECT d.task_id FROM task_dependencies d JOIN blocked_tasks b ON b.id=d.prerequisite
    WHERE d.workspace=:workspace
    UNION
    SELECT h.task_id FROM artifact_heads h JOIN artifact_dependencies d
        ON d.workspace=h.workspace AND d.version=h.version
    JOIN blocked_tasks b ON b.id=d.task_id
    WHERE h.workspace=:workspace
)
"""
