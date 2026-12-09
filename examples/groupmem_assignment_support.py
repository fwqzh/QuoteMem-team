"""Check that a proposed resolution quotes an explicit assignment of the requested field."""

import re

from examples.groupmem_assignment_evidence import CANNOT_CONFIRM, PERSON, ROLE, assignments, field_text
from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_source_spans import normalized_label
from quotemem_team.search import terms


HOLDER_FIRST = re.compile(rf"^(?P<holder>{PERSON})\s+is\s+(?:the\s+)?(?P<field>[^.!?]{{2,100}}?\b{ROLE}\b(?:\s+for\s+[^.!?]{{2,70}})?)$", re.I)
ROLE_WORDS = {"owner", "approver", "point", "contact", "delegate", "backup", "lead", "responsible", "ownership"}


def supports_assignment(resolution):
    """Require a named holder and overlapping field words in the very same reply clause."""
    witness = resolution.witness
    if CANNOT_CONFIRM.search(witness.quote):
        return False
    target = terms(resolution.request.field) - SEARCH_NOISE - ROLE_WORDS
    if not target:
        return False
    claims = [(row.field, row.holder) for row in assignments(witness.message) if row.holder and row.span == witness]
    explicit = HOLDER_FIRST.fullmatch(witness.quote.rstrip(".!"))
    if explicit:
        claims.append((field_text(explicit["field"]), explicit["holder"]))
    holder = normalized_label(resolution.holder)
    return any(
        holder == normalized_label(candidate) and target <= (terms(field) - ROLE_WORDS)
        for field, candidate in claims
    )
