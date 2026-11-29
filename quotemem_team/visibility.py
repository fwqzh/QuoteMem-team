"""Workspace audiences and visibility over task and artifact provenance."""


def role_scope(actor):
    return f"role:{actor['role']}"


def scoped(actor):
    return {"workspace": actor["workspace"], "owner": actor["principal"],
            "role_scope": role_scope(actor), "is_admin": actor["role"] == "admin"}


MAINTAINER_SUFFIX = ":maintainers"


def room_audience(scope):
    """Parse a room audience label into its trusted Room id and class."""
    if not isinstance(scope, str) or not scope.startswith("room:"):
        return None
    from .rooms import room_id

    name = scope[5:]
    if name.endswith(MAINTAINER_SUFFIX):
        return room_id(name[:-len(MAINTAINER_SUFFIX)]), "maintainers"
    return room_id(name), "room"


def visible_sql(alias):
    return (f"({alias}.scope='team' OR {alias}.scope=:role_scope "
            f"OR ({alias}.scope='private' AND {alias}.owner=:owner) "
            f"OR (substr({alias}.scope,1,5)='room:' AND EXISTS (SELECT 1 FROM room_members room_access "
            f"WHERE room_access.workspace={alias}.workspace AND room_access.principal=:owner AND ("
            f"{alias}.scope='room:'||room_access.room_id OR "
            f"(room_access.role='maintainer' AND {alias}.scope='room:'||room_access.room_id||':maintainers')))))")


def permits_derivation(target_scope, source_scope):
    """Evidence can narrow from a Room to its maintainers."""
    return (source_scope == "team" or target_scope == source_scope or (
        source_scope.startswith("room:") and target_scope == source_scope + MAINTAINER_SUFFIX
    ))


def readable_support_sql(target, source):
    return (f"({source}.scope='team' OR ({source}.scope={target}.scope AND "
            f"({source}.scope<>'private' OR {source}.owner={target}.owner)) OR "
            f"(substr({source}.scope,1,5)='room:' AND {target}.scope={source}.scope||':maintainers'))")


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
