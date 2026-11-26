"""Shared data visibility over task and artifact provenance."""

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
