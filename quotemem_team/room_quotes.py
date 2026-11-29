"""Use QuoteMem's native quote locator for exact Team evidence excerpts."""

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.quote_location import LocatedQuote, locate_quote
from quotemem.core.readability import MaskedText, RenderSegment

from .store import Problem


_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def quote_span(evidence_id, original, excerpt):
    """Return QuoteMem's half-open byte range and the original rendered text."""
    # Migrated Team IDs are UUIDs. Map the same 128 bits losslessly to the
    # ULID wire alphabet; the legacy identifier still addresses the Team row.
    value = int(evidence_id, 16)
    raw = original.encode("utf-8")
    identity = "".join(_ALPHABET[(value >> shift) & 31] for shift in range(125, -1, -5))
    source = MaskedText(original, (RenderSegment(identity, 0, len(raw), 0, len(original)),))
    exact = locate_quote(excerpt, source)
    if not isinstance(exact, LocatedQuote) or len(exact.spans) != 1:
        raise Problem(422, "ungrounded_candidate")
    span = exact.spans[0]
    return span, render(span, original)


def render(span: QuoteSpanV1, original):
    return original.encode("utf-8")[span.byte_start:span.byte_end].decode("utf-8")
