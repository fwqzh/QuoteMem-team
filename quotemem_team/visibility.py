"""Workspace audiences and visibility over task and artifact provenance."""


def role_scope(actor):
    return f"role:{actor['role']}"


def scoped(actor):
    return {"workspace": actor["workspace"], "owner": actor["principal"],
            "role_scope": role_scope(actor), "is_admin": actor["role"] == "admin"}


def visible_sql(alias):
    return (f"({alias}.scope='team' OR {alias}.scope=:role_scope "
            f"OR ({alias}.scope='private' AND {alias}.owner=:owner) "
            f"OR (substr({alias}.scope,1,5)='room:' AND EXISTS (SELECT 1 FROM room_members room_access "
            f"WHERE room_access.workspace={alias}.workspace AND room_access.room_id=substr({alias}.scope,6) "
            "AND room_access.principal=:owner)))")


def permits_derivation(target_scope, source_scope):
    """Workspace-wide inputs can narrow; room inputs stay in their exact room."""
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
