"""Temporal helpers shared by the EverMem and GroupMem benchmark runners.

The duration scaffold is opt-in and deliberately narrow: it only reads a
``Final:`` segment for questions that ask for a duration/interval. Every other
answer, including multiple-choice answers, is returned unchanged.
"""

import re
from datetime import date, datetime, timedelta

from examples.evaluation_adapter import DURATION_CONVENTION, INTERVAL_SEPARATOR


WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
DATE_TOKEN = re.compile(r"\d{4}-\d{2}-\d{2}")
DATE_PAIR = re.compile(r"(\d{4}-\d{2}-\d{2})\s*\|\s*(\d{4}-\d{2}-\d{2})")
WORKDAY_HINT = re.compile(r"person[- ]days|work\s*days|working days|business days", re.I)
DURATION_INTENT = re.compile(
    r"how\s+(?:long|much\s+time)|how\s+many\s+(?:days|weeks|months|working\s+days|"
    r"work\s*days|business\s+days)|person[- ]days|"
    r"(?:time|days?)\s+(?:passed|elapsed|between|from)|"
    r"\b(?:duration|interval|elapsed|timespan|time\s+span)\b|"
    r"how\s+long\s+(?:did|does|was|were|has|had)|"
    r"(?:took|take|lasted|lasting)\s+\d+\s+days",
    re.I,
)
TEMPORAL_RECIPE = "v4-date-interval"
DEFAULT_COUNTING_MODE = DURATION_CONVENTION


def annotate_dates(passage):
    """Add the weekday and resolved relative dates to timestamped message lines."""
    lines = []
    for line in passage.splitlines():
        match = re.match(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})\s+(.*)$", line)
        if match is None:
            lines.append(line)
            continue
        day = datetime.strptime(match.group(1), "%Y-%m-%d")
        body = re.sub(r"\btoday\b", f"today ({day:%Y-%m-%d})", match.group(3), flags=re.IGNORECASE)
        body = re.sub(r"\btomorrow\b", f"tomorrow ({(day + timedelta(days=1)):%Y-%m-%d})", body,
                      flags=re.IGNORECASE)

        def resolve(match):
            key = match.group(0)[:3].title()
            if key not in WEEKDAYS:
                return match.group(0)
            delta = (WEEKDAYS.index(key) - day.weekday()) % 7
            return f"{match.group(0)} ({(day + timedelta(days=delta)):%Y-%m-%d})"

        body = re.sub(r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)(?:day|sday|nesday|rsday|urday)?\b", resolve, body,
                      flags=re.IGNORECASE)
        lines.append(f"{match.group(1)}{line[len(match.group(1))]}{match.group(2)} [{WEEKDAYS[day.weekday()]}] {body}")
    return "\n".join(lines)


def annotate_within_budget(passages, budget):
    """Annotate passages and drop trailing ones until the UTF-8 byte cap holds.

    The byte count includes the two-byte ``"\\n\\n"`` separator that the replay
    validator adds between passages. Whole passages are removed, so no UTF-8
    code point is ever split.
    """
    if type(budget) is not int or budget < 1:
        raise ValueError("budget must be a positive integer")
    annotated = [annotate_dates(passage) for passage in passages]
    while len(annotated) > 1 and len("\n\n".join(annotated).encode("utf-8")) > budget:
        annotated.pop()
    if annotated and len("\n\n".join(annotated).encode("utf-8")) > budget:
        return []
    return annotated


def question_text(question):
    """Return the natural-language question from a QA row or a bare string."""
    if isinstance(question, str):
        return question
    return str(question.get("Q") or question.get("question") or "")


def question_category(question):
    identifier = question.get("id", "") if isinstance(question, dict) else ""
    parts = str(identifier).split("_")
    return parts[1] if len(parts) > 1 else ""


def is_multiple_choice(question):
    return bool(isinstance(question, dict) and question.get("options"))


def duration_intent(question):
    """True for natural-language duration/interval questions.

    Workday wording (``person-days``, ``working days``, ...) is itself a
    duration signal even when the sentence does not contain an explicit
    "how long" phrase, so it is accepted alongside ``DURATION_INTENT``.
    """
    text = question_text(question)
    return bool(WORKDAY_HINT.search(text) or DURATION_INTENT.search(text))


def final_segment(text):
    """Return the value after the last ``Final:`` marker, else ``""``.

    A raw final line is deliberately not accepted here: the duration scaffold
    must only rewrite an explicitly marked answer.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in reversed(lines):
        low = line.lower().lstrip("*# ")
        if low.startswith("final:"):
            return line.split(":", 1)[1].strip().strip("*").strip()
    return ""


def final_pairs(text):
    """Parse complete ``YYYY-MM-DD|YYYY-MM-DD`` pairs from one Final segment.

    All date-like tokens must belong to a complete, calendar-valid, non-reversed
    pair. A single invalid token, a reversed pair, or a partially parsed
    multi-pair answer rejects the whole segment instead of rewriting a subset.
    The returned values are ``date`` objects, in first-seen order.
    """
    matches = list(DATE_PAIR.finditer(text or ""))
    if not matches or len(DATE_TOKEN.findall(text or "")) != 2 * len(matches):
        return []
    pairs = []
    for match in matches:
        try:
            first, second = date.fromisoformat(match.group(1)), date.fromisoformat(match.group(2))
        except ValueError:
            return []
        if second < first:
            return []
        pairs.append((first, second))
    return pairs


def span_days(first, second, mode):
    """Day span in workdays (Mon-Fri inclusive), calendar-inclusive or exclusive."""
    if second < first:
        first, second = second, first
    if mode == "workdays":
        # Full weeks always contain five weekdays; inspect at most the six
        # remaining days. This never increments a date past date.max.
        full_weeks, remainder = divmod((second - first).days + 1, 7)
        count = full_weeks * 5
        for offset in range(remainder):
            if (first.weekday() + offset) % 7 < 5:
                count += 1
        return count
    span = (second - first).days
    if mode == "calendar_inclusive":
        return span + 1
    if mode == "exclusive":
        return span
    raise ValueError(f"Unknown day-count mode: {mode}")


def format_interval(pairs):
    """Render parsed anchor pairs as normalized ISO date intervals.

    The memory/answer layer emits dates only. Counting conventions belong to
    the evaluation adapter (``examples.evaluation_adapter``), not here.
    """
    return "; ".join(f"{first.isoformat()}{INTERVAL_SEPARATOR}{second.isoformat()}"
                     for first, second in pairs)


def counting_mode(question, category_name=None, *, legacy_category=False):
    """Return the single declared counting convention.

    By default workday wording selects workdays and every other duration
    question uses the calendar-inclusive convention. ``category_name`` is
    accepted for call compatibility but is ignored unless the caller
    explicitly opts into the archived experiment convention with
    ``legacy_category=True``.
    """
    if WORKDAY_HINT.search(question_text(question)):
        return "workdays", "working days"
    if legacy_category:
        category_name = category_name if category_name is not None else question_category(question)
        if category_name == "TP":
            return "calendar_inclusive", "days"
        return "exclusive", "days"
    return DEFAULT_COUNTING_MODE, "days"


def apply_duration_scaffold(reply, question, category_name=None, *, legacy=False):
    """Replace a duration answer with its normalized date interval.

    Returns ``reply`` unchanged when the question is not a duration/interval
    question, when it is multiple choice, when there is no actual ``Final:``
    line, or when its Final segment is not entirely made of valid non-reversed
    date pairs. Multiple pairs remain in first-seen source order.

    The default output is the deployment/evaluation contract: an ISO interval
    such as ``2025-03-12 → 2025-04-14``. ``legacy=True`` reproduces the old
    category-conditioned day-count string only for archived experiment
    compatibility; no default path consults a benchmark category.
    """
    if is_multiple_choice(question) or not duration_intent(question):
        return reply
    pairs = final_pairs(final_segment(reply))
    if not pairs:
        return reply
    if not legacy:
        return format_interval(pairs)
    mode, unit = counting_mode(question, category_name, legacy_category=True)
    spans = [span_days(first, second, mode) for first, second in pairs]
    cited = "; ".join(f"{first.isoformat()} to {second.isoformat()}" for first, second in pairs)
    return f"{sum(spans)} {unit} ({cited})"
