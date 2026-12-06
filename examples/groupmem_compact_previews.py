"""Fit more exact source previews by writing repeated metadata once."""

from collections import OrderedDict


class CompactPreviews:
    def __init__(self):
        self.scopes = OrderedDict()
        self.speakers = OrderedDict()
        self.entries = []
        self.rows = []

    def _labels(self, entry):
        source = entry.quote.message
        scope = (source.channel, entry.phase)
        speaker = (source.author, source.role)
        return scope, speaker

    @staticmethod
    def _row(entry, scope, speaker):
        source = entry.quote.message
        quote = " ".join(entry.quote.quote.split())
        return f"{source.node} | {source.timestamp} | S{scope} | P{speaker} | {quote}"

    def _trial(self, entry):
        scope, speaker = self._labels(entry)
        scope_number = self.scopes.get(scope, len(self.scopes) + 1)
        speaker_number = self.speakers.get(speaker, len(self.speakers) + 1)
        row = self._row(entry, scope_number, speaker_number)
        scope_line = f"S{scope_number} | {scope[0]} | {scope[1] or '—'}" if scope not in self.scopes else ""
        speaker_line = f"P{speaker_number} | {speaker[0]} | {speaker[1] or '—'}" if speaker not in self.speakers else ""
        return row, scope_line, speaker_line

    def add(self, entry):
        scope, speaker = self._labels(entry)
        self.scopes.setdefault(scope, len(self.scopes) + 1)
        self.speakers.setdefault(speaker, len(self.speakers) + 1)
        self.rows.append(self._row(entry, self.scopes[scope], self.speakers[speaker]))
        self.entries.append(entry)

    def render(self):
        channel = ["Scopes (channel | phase)"]
        author = ["Speakers (user | role)"]
        for (name, phase), i in self.scopes.items():
            channel.append(f"S{i} | {name} | {phase or '—'}")
        for (user, role), i in self.speakers.items():
            author.append(f"P{i} | {user} | {role or '—'}")
        return "\n".join([*channel, *author, "Source previews", *self.rows])

    def supplemental(self, ranked, count, limit, *, maximum_added=50):
        """Keep every existing preview and append whole entries within the wire budget."""
        budget = limit - count(self.render())
        known = {item.node for item in self.entries}
        added = []
        for entry in ranked:
            if len(added) >= maximum_added or budget < 18:
                break
            if entry.node in known:
                continue
            components = self._trial(entry)
            cost = sum(count(part) + 1 for part in components if part) + 2
            if cost > budget:
                continue
            self.add(entry)
            known.add(entry.node)
            budget -= cost
            added.append(entry)
        if not added or count(self.render()) <= limit:
            return added
        # Tokenizers can join across newline boundaries. Rebuild after any exact-budget correction.
        before = self.entries[:len(self.entries) - len(added)]
        while added and count(self.render()) > limit:
            added.pop()
            self.__init__()
            for item in [*before, *added]:
                self.add(item)
        return added
