"""Use nearby in-scope and out-of-scope originals to refine a conversation search."""

import numpy as np

from examples.groupmem_episode_index import GENERIC_LABEL, normalized
from quotemem_team.search import terms


def named_scopes(archive, question):
    """Resolve explicit project and phase labels, keeping genuine ambiguity."""
    text = f" {normalized(question)} "
    labels = (archive.channel_labels, archive.phase_labels)
    matched = []
    for group in labels:
        phrases = {label for label in group.values()
                   if len(terms(label)) >= 2 and terms(label) - GENERIC_LABEL and f" {label} " in text}
        matched.append({label for label in phrases
                        if not any(f" {label} " in f" {longer} " for longer in phrases - {label})})
    channels, phases = matched
    if not channels and not phases:
        return set()
    return {scope for scope in archive.episodes if
            (not channels or archive.channel_labels[scope] in channels) and
            (not phases or archive.phase_labels.get(scope) in phases)}


def rank_feedback(nodes, matrix, query, allowed, seen, *, limit=26):
    """Compare equal-depth searches over the same original embeddings.

    The positive and contrast examples are ranked by the untouched query.
    Both constrained routes search the same explicit conversation scope.
    """
    if limit <= 0:
        raise ValueError("The candidate limit must be positive")
    scores = matrix @ query
    order = np.argsort(-scores, kind="stable")
    shown = np.array([node in seen for node in nodes], dtype=bool)
    scoped = np.array([node in allowed for node in nodes], dtype=bool)
    global_hits = order[~shown[order]][:limit]
    local_order = order[scoped[order]]
    local_hits = local_order[~shown[local_order]][:limit]

    if len(local_order) >= 4 and np.count_nonzero(~scoped) >= 4:
        positive = local_order[:8]
        negative = order[~scoped[order]][:8]
        refined = query + 0.65 * (matrix[positive].mean(axis=0) - matrix[negative].mean(axis=0))
        pool = np.flatnonzero(scoped & ~shown)
        ranks = np.argsort(-(matrix[pool] @ refined), kind="stable")
        contrast_hits = pool[ranks[:limit]]
    else:
        contrast_hits = local_hits

    def merge(one, two):
        # The unfiltered list backfills when a named scope has too few unseen sources.
        blended = [idx for a, b in zip(one, two) for idx in (a, b)]
        return list(dict.fromkeys([*blended, *one, *two]))[:limit]

    return {key: [nodes[idx] for idx in group] for key, group in {
        "global": global_hits,
        "scope": merge(global_hits, local_hits),
        "feedback": merge(global_hits, contrast_hits),
    }.items()}
