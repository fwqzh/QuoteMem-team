"""Extract source-grounded event/decision/lesson/profile records.

Extraction is corpus-driven: it reads dialogue messages, never question options,
gold answers, or benchmark category IDs. Every emitted record carries the exact
channel, timestamp, speaker, and a contiguous verbatim quote from one message.
Unparseable timestamps and records that cannot be grounded are dropped rather
than guessed.
"""

import re
from dataclasses import dataclass, replace
from datetime import datetime

from examples.memory_store import (MAX_QUOTE_CHARS, SOURCE_EXCERPT_CHARS,
                                   MemoryRecord, MemoryStore)
from examples.memory_router import _scope_matches
from examples.replay_reports import dialogue_messages

COMPLETION = re.compile(
    r"has been completed|\bcompleted\b|\bfinished\b|\bconcluded\b|\bwrapped up\b|"
    r"\bdelivered\b|\bfinalized\b", re.I)
START = re.compile(
    r"kick(?:ed)? off|\bbegan\b|\bofficially launch(?:ing|ed)\b|\bis launching\b|"
    r"\bstarted\b", re.I)
ARTIFACT = re.compile(
    r"\[([^\]\n]{2,60})\]|[\"'`]([^\"'`\n]{2,60})[\"'`]|"
    r"\b([A-Z][A-Za-z0-9&/-]*(?: [A-Z][A-Za-z0-9&/-]*){1,4})\b")
DECISION = re.compile(
    r"\bmust\b|\benforce\b|\bpolicy\b|red line|system-level|guideline|"
    r"final decision|\bdecided\b|\bagreed\b|\blocked(?: in)?\b|\brequire(?:ment)?\b", re.I)
COMMITTED = re.compile(
    r"\bconfirmed\b|\blocked\b|\bfinal decision\b|\bwe will\b|\bdecided\b|\bagreed\b", re.I)
TENTATIVE = re.compile(
    r"\bassuming\b|\bmaybe\b|\bshould we\b|\bproposal\b|\bconsidering\b|\bmight\b|"
    r"\bperhaps\b", re.I)
SUPERSEDES = re.compile(
    r"\breplace(?:s|d)?\b|\binstead of\b|\bno longer\b|\bsupersede(?:s|d)?\b|"
    r"\brevoke(?:s|d)?\b|\bcancel(?:s|led)?\b|\brollback\b|\brevert\b", re.I)
LESSON = re.compile(
    r"taught (?:me|us)|\blike we saw in\b|\bwe (?:learned|saw|found|lost)\b|"
    r"burned (?:me|us)\b|\blesson (?:from|is)\b|\bfrom experience\b|\blast time\b|"
    r"\bIn Project [A-Z][\w-]*\b", re.I)
TERM = re.compile(r"[a-z0-9_]+")
TECHNICAL_ID = re.compile(r"\b[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+\b")
STOP = set(
    "the a an and or of for to in on by is are was were do does did with that this "
    "we our us i you he she they it should would could must will be been has have had "
    "at as from into about after before policy rule system level final decision".split()
)


@dataclass(frozen=True)
class IngestResult:
    store: MemoryStore
    records: tuple
    rejected: int
    stats: dict


def parse_timestamp(value):
    text = str(value or "").strip().replace("Z", "+00:00")
    if not text:
        raise ValueError("missing timestamp")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(f"invalid timestamp: {value!r}")


def _sentence_window(content, start, end, target=SOURCE_EXCERPT_CHARS,
                     maximum=MAX_QUOTE_CHARS):
    """A contiguous quote around one match, never longer than ``maximum``."""
    if len(content) <= maximum:
        return content
    # Prefer a sentence-like window, then clamp to the UTF-8-safe character cap.
    left = max(content.rfind(mark, 0, start) for mark in ".!?;\n")
    right_candidates = [position for position in
                        (content.find(mark, end) for mark in ".!?;\n") if position >= 0]
    right = min(right_candidates) + 1 if right_candidates else len(content)
    left = 0 if left < 0 else left + 1
    if right - left > maximum:
        lead = max(0, min(target // 3, start - left))
        quote_start = max(left, start - lead)
        quote_start = min(quote_start, max(left, right - maximum))
        quote = content[quote_start:quote_start + maximum]
        if end - start > maximum:
            quote = content[start:start + maximum]
        return quote
    if right - left < 20:
        quote_start = max(0, min(start, len(content) - maximum))
        return content[quote_start:quote_start + maximum]
    return content[left:right]


def quote_for(content, pattern, *, maximum=MAX_QUOTE_CHARS):
    """Return a verbatim quote containing the first match of ``pattern``."""
    match = pattern.search(content)
    if match is None:
        raise ValueError("cannot quote a non-matching message")
    return _sentence_window(content, match.start(), match.end(), maximum=maximum)


def _artifact(content, speaker_names):
    for match in ARTIFACT.finditer(content):
        name = next((group.strip() for group in match.groups() if group), "")
        if not name:
            continue
        if name.casefold() in speaker_names:
            continue
        if name.casefold() in {"the", "this", "that", "project", "task"}:
            continue
        return name[:80]
    return ""


def _scope(text, artifact=""):
    if artifact:
        return artifact.casefold()
    terms = [token for token in TERM.findall(text.lower())
             if len(token) > 3 and token not in STOP
             and not SUPERSEDES.search(token)
             and token not in {"old", "new", "later", "maybe", "should", "instead"}]
    return " ".join(dict.fromkeys(terms))[:120]


def is_verbatim(record, message_content):
    """True only when the record text is a contiguous substring of the source."""
    return isinstance(record, MemoryRecord) and record.text in message_content


def _profile_aspect(text):
    lowered = text.lower()
    if any(word in lowered for word in ("i will", "i'll", "i own", "my job", "responsible")):
        return "ownership"
    if any(word in lowered for word in ("i think", "i prefer", "in my view", "i like")):
        return "style"
    return "style"


def extract_events(messages, speaker_names=()):
    records = []
    speakers = {name.casefold() for name in speaker_names}
    for message in messages:
        content = message["content"]
        action = "complete" if COMPLETION.search(content) else (
            "start" if START.search(content) else "")
        if not action:
            continue
        artifact = _artifact(content, speakers)
        try:
            timestamp = parse_timestamp(message["timestamp"])
        except ValueError:
            continue
        quote = quote_for(content, COMPLETION if action == "complete" else START)
        records.append(MemoryRecord(
            kind="event", text=quote, source=message["channel"], timestamp=timestamp,
            speaker=message["speaker"], actor=message["speaker"], artifact=artifact,
            action=action))
    return records


def extract_decisions(messages):
    records = []
    for message in messages:
        content = message["content"]
        if not DECISION.search(content) and not SUPERSEDES.search(content):
            continue
        try:
            timestamp = parse_timestamp(message["timestamp"])
        except ValueError:
            continue
        if TENTATIVE.search(content):
            commitment = "tentative"
        elif COMMITTED.search(content):
            commitment = "committed"
        else:
            commitment = "proposal"
        artifact = _artifact(content, {message["speaker"].casefold()})
        marker = DECISION if DECISION.search(content) else SUPERSEDES
        quote = quote_for(content, marker)
        records.append(MemoryRecord(
            kind="decision", text=quote, source=message["channel"], timestamp=timestamp,
            speaker=message["speaker"], actor=message["speaker"], artifact=artifact,
            scope=_scope(content, artifact), commitment=commitment))
    return records


def extract_lessons(messages):
    records = []
    for message in messages:
        content = message["content"]
        if not LESSON.search(content):
            continue
        try:
            timestamp = parse_timestamp(message["timestamp"])
        except ValueError:
            continue
        artifact = _artifact(content, {message["speaker"].casefold()})
        records.append(MemoryRecord(
            kind="lesson", text=quote_for(content, LESSON), source=message["channel"],
            timestamp=timestamp, speaker=message["speaker"], artifact=artifact,
            scope=_scope(content, artifact)))
    return records


def extract_profiles(messages, *, limit=6, max_chars=250):
    """Latest own messages per speaker, emitted as exact quoted samples."""
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive integer")
    if type(max_chars) is not int or not 1 <= max_chars <= MAX_QUOTE_CHARS:
        raise ValueError(f"max_chars must be between 1 and {MAX_QUOTE_CHARS}")
    by_speaker = {}
    for message in messages:
        by_speaker.setdefault(message["speaker"], []).append(message)
    records = []
    for speaker in sorted(by_speaker):
        for message in by_speaker[speaker][-limit:]:
            content = message["content"]
            if not content.strip():
                continue
            try:
                timestamp = parse_timestamp(message["timestamp"])
            except ValueError:
                continue
            records.append(MemoryRecord(
                kind="profile", text=content[:max_chars], source=message["channel"],
                timestamp=timestamp, speaker=speaker, member=speaker,
                aspect=_profile_aspect(content)))
    return records


def _normalize_verdict(verdict, batch):
    """Normalize a verifier reply to a set of accepted batch indices.

    Anything ambiguous rejects the whole batch (fail closed).
    """
    if isinstance(verdict, dict):
        verdict = verdict.get("accepted", verdict.get("keep", verdict.get("indices")))
    if verdict is None:
        return set()
    if isinstance(verdict, (list, tuple, set)):
        if not verdict:
            return set()
        if all(isinstance(value, bool) for value in verdict):
            if len(verdict) != len(batch):
                return set()
            return {index for index, keep in enumerate(verdict) if keep}
        if all(type(value) is int and 0 <= value < len(batch) for value in verdict):
            return set(verdict)
        if all(isinstance(value, MemoryRecord) for value in verdict):
            ids = {record.record_id for record in verdict}
            return {index for index, record in enumerate(batch) if record.record_id in ids}
        ids = {getattr(record, "record_id", None) for record in batch}
        accepted = {value for value in verdict if value in ids}
        if accepted:
            return {index for index, record in enumerate(batch) if record.record_id in accepted}
        return set()
    return set()


def link_supersessions(records):
    """Attach supersession IDs only for explicit, non-tentative retractions.

    Speculative language (``maybe``/``proposal``/``considering``) never creates
    a link. The returned records preserve order; only the later confirmed
    decision gains a ``supersedes`` ID.
    """
    records = list(records)
    decisions = [(index, record) for index, record in enumerate(records)
                 if record.kind == "decision"]
    decisions.sort(key=lambda item: item[1].sort_key)
    linked = {}
    for position, (later_index, later) in enumerate(decisions):
        if later.commitment != "committed" or not SUPERSEDES.search(later.text):
            continue
        for _earlier_index, earlier in decisions[:position]:
            if earlier.record_id in linked.values():
                continue
            if earlier.timestamp < later.timestamp and _scope_matches(earlier, later):
                linked[later_index] = earlier.record_id
                break
    for index, target in linked.items():
        records[index] = replace(records[index], supersedes=target)
    return records


def verify_records(records, verifier, *, batch_size=15):
    """Apply an injected verifier in bounded batches; malformed output fails closed."""
    if verifier is None:
        return list(records)
    if not callable(verifier):
        raise TypeError("verifier must be callable or None")
    if type(batch_size) is not int or batch_size < 1:
        raise ValueError("batch_size must be a positive integer")
    accepted = []
    records = list(records)
    for start in range(0, len(records), batch_size):
        batch = records[start:start + batch_size]
        try:
            keep = _normalize_verdict(verifier(list(batch)), batch)
        except Exception:
            keep = set()
        accepted.extend(batch[index] for index in sorted(keep))
    return accepted


def source_index(dialogue):
    """Map each source identity to the exact candidate message texts."""
    sources = {}
    for message in dialogue_messages(dialogue):
        try:
            stamp = parse_timestamp(message["timestamp"]).isoformat()
        except ValueError:
            continue
        key = (message["channel"], stamp, message["speaker"])
        sources.setdefault(key, []).append(message["content"])
    return sources


def ingest_dialogue(dialogue, *, verifier=None, batch_size=15):
    """Extract, optionally verify, and insert every grounded record."""
    messages = dialogue_messages(dialogue)
    speakers = sorted({message["speaker"] for message in messages if message["speaker"]})
    extracted = [
        *extract_events(messages, speakers),
        *extract_decisions(messages),
        *extract_lessons(messages),
        *extract_profiles(messages),
    ]
    extracted = link_supersessions(extracted)
    # Fail closed on any quote that is not a contiguous substring of a source
    # message before an optional verifier sees it.
    from examples.memory_router import grounded as filter_grounded
    grounded = filter_grounded(extracted, source_index(dialogue))
    kept = verify_records(grounded, verifier, batch_size=batch_size) if verifier else grounded
    store = MemoryStore()
    added = store.add_all(kept)
    rejected = len(extracted) - added
    stats = {**store.stats(), "extracted": len(extracted), "kept": added,
             "rejected": rejected, "verifier": verifier is not None}
    return IngestResult(store=store, records=tuple(kept), rejected=rejected, stats=stats)


ingest = ingest_dialogue


__all__ = [
    "IngestResult", "parse_timestamp", "quote_for", "is_verbatim", "extract_events",
    "extract_decisions", "extract_lessons", "extract_profiles", "link_supersessions",
    "verify_records", "ingest_dialogue",
]
