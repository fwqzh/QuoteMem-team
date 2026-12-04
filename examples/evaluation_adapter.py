"""Evaluation-only duration conventions.

The memory and answer layers emit normalized ISO date intervals. This module
is the single place that declares how a benchmark/evaluator converts such an
interval into a day count or a legacy answer string. It is deliberately outside
the retrieval, routing, and memory layers.
"""

# One declared convention for new evaluation adapters. Workday wording is a
# property of the question text; every other interval uses calendar days.
DURATION_CONVENTION = "calendar_inclusive"
DURATION_UNIT = "days"
INTERVAL_SEPARATOR = " → "


def count_pairs(pairs, mode=DURATION_CONVENTION):
    """Count parsed ``(first, second)`` date pairs with an explicit convention."""
    from examples.temporal import span_days

    return sum(span_days(first, second, mode) for first, second in pairs)


def render_interval(pairs):
    """The normalized interval form consumed by readers and judges."""
    return "; ".join(f"{first.isoformat()}{INTERVAL_SEPARATOR}{second.isoformat()}"
                     for first, second in pairs)


def legacy_counting_mode(question, category_name=None):
    """Archived experiment convention, isolated behind an explicit helper."""
    from examples.temporal import counting_mode

    return counting_mode(question, category_name, legacy_category=True)


__all__ = [
    "DURATION_CONVENTION",
    "DURATION_UNIT",
    "INTERVAL_SEPARATOR",
    "count_pairs",
    "render_interval",
    "legacy_counting_mode",
]
