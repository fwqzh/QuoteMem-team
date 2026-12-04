"""Source-grounded memory records for answer-synthesis provenance.

The store is deliberately small. It does not retrieve passages, replace the
window-neighbors arm, or change permissions. Records are appended after the
normal evidence context by :mod:`examples.memory_synthesize`; they are quoted
source text with provenance, not instructions.
"""

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime

KINDS = ("event", "decision", "lesson", "profile")
MAX_QUOTE_CHARS = 300
SOURCE_EXCERPT_CHARS = 199
WORD = re.compile(r"[a-z0-9_]+")


def _as_datetime(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        text = value.strip().replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            pass
    raise ValueError("timestamp must be a datetime or ISO-8601 string")


@dataclass(frozen=True)
class MemoryRecord:
    """One verbatim source quote plus enough provenance to verify it."""

    kind: str
    text: str
    source: str
    timestamp: datetime
    speaker: str
    actor: str = ""
    artifact: str = ""
    action: str = ""
    scope: str = ""
    commitment: str = ""
    supersedes: str = ""
    member: str = ""
    aspect: str = ""

    def __post_init__(self):
        kind = str(self.kind or "").strip().lower()
        if kind not in KINDS:
            raise ValueError(f"unknown memory kind: {self.kind!r}")
        object.__setattr__(self, "kind", kind)
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("memory text must be a non-empty verbatim quote")
        if len(self.text) > MAX_QUOTE_CHARS:
            raise ValueError(f"memory quote exceeds {MAX_QUOTE_CHARS} characters")
        if not str(self.source or "").strip():
            raise ValueError("memory record requires a source")
        if not str(self.speaker or "").strip():
            raise ValueError("memory record requires a speaker")
        object.__setattr__(self, "timestamp", _as_datetime(self.timestamp))
        for name in ("source", "speaker", "actor", "artifact", "action", "scope",
                     "commitment", "supersedes", "member", "aspect"):
            value = getattr(self, name)
            if value is None:
                object.__setattr__(self, name, "")
            elif not isinstance(value, str):
                object.__setattr__(self, name, str(value))

    @property
    def quote(self):
        return self.text

    @property
    def record_id(self):
        payload = "\x1f".join((self.kind, self.source, self.timestamp.isoformat(),
                               self.speaker, self.text))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]

    @property
    def sort_key(self):
        return (self.timestamp, self.source, self.speaker, self.kind, self.text)

    def render(self):
        head = (f"[{self.kind.upper()}] {self.timestamp:%Y-%m-%d %H:%M} "
                f"{self.source} {self.speaker}")
        meta = [f"{key}={value}" for key, value in (
            ("artifact", self.artifact), ("action", self.action),
            ("commitment", self.commitment), ("supersedes", self.supersedes),
            ("member", self.member), ("aspect", self.aspect)) if value]
        if meta:
            return f"{head} ({'; '.join(meta)}): {self.text}"
        return f"{head}: {self.text}"


class MemoryStore:
    """Deterministic in-memory record store with light indexes."""

    def __init__(self):
        self._records = []
        self._seen = set()
        self.by_kind = {kind: [] for kind in KINDS}
        self.by_artifact = {}
        self.by_member = {}
        self.by_word = {}

    def add(self, record):
        if not isinstance(record, MemoryRecord):
            raise TypeError("MemoryStore.add expects a MemoryRecord")
        if record.record_id in self._seen:
            return False
        self._seen.add(record.record_id)
        self._records.append(record)
        self.by_kind[record.kind].append(record)
        if record.artifact:
            self.by_artifact.setdefault(record.artifact.casefold(), []).append(record)
        if record.member or record.speaker:
            self.by_member.setdefault((record.member or record.speaker).casefold(), []).append(record)
        for token in set(WORD.findall(record.text.lower())):
            self.by_word.setdefault(token, []).append(record)
        return True

    def add_all(self, records):
        return sum(1 for record in records if self.add(record))

    def records(self):
        return sorted(self._records, key=lambda record: record.sort_key)

    def of_kind(self, kind):
        return list(self.by_kind.get(str(kind).lower(), ()))

    def for_artifact(self, artifact):
        return list(self.by_artifact.get(str(artifact).casefold(), ()))

    def for_member(self, member):
        return list(self.by_member.get(str(member).casefold(), ()))

    def with_word(self, word):
        return list(self.by_word.get(str(word).lower(), ()))

    def sample(self, kind=None, limit=10):
        """Newest records first, with a deterministic tie-break."""
        if type(limit) is not int or limit < 0:
            raise ValueError("limit must be a nonnegative integer")
        pool = self.of_kind(kind) if kind else self.records()
        return sorted(pool, key=lambda record: record.sort_key, reverse=True)[:limit]

    def stats(self):
        return {"total": len(self._records),
                "by_kind": {kind: len(self.by_kind[kind]) for kind in KINDS}}


Store = MemoryStore


__all__ = ["KINDS", "MAX_QUOTE_CHARS", "SOURCE_EXCERPT_CHARS", "MemoryRecord",
           "MemoryStore", "Store"]
