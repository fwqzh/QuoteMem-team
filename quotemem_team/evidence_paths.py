"""Use published revision relationships to find original supporting context."""

import json
from collections import defaultdict


SEED_LIMIT = 8
SUPPORT_LIMIT = 4
SUPPORTS_PER_RESULT = 2


def support_candidates(db, ordered):
    """Return support edges for a bounded set of already authorized hits."""
    if not ordered:
        return {}
    seeds = [row["revision_id"] for row in ordered[:SEED_LIMIT]]
    grouped = defaultdict(list)
    for row in db.execute(
        "SELECT child,parent FROM version_dependencies "
        "WHERE child IN (SELECT value FROM json_each(?)) ORDER BY child,parent",
        (json.dumps(seeds),),
    ):
        grouped[row["child"]].append(row["parent"])
    return grouped


def for_hit(revision, groups, readable):
    """Only return parents that passed the normal context visibility check."""
    accepted = (readable[parent] for parent in groups.get(revision, ()) if parent in readable)
    return list(accepted)[:SUPPORTS_PER_RESULT]
