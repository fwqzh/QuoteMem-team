"""Plan complete local source blocks around ranked conversation matches."""


class MatchWindows:
    """Lazily build chronologically ordered pages from the approved archive."""

    def __init__(self, archive):
        self.archive = archive
        self.scopes = {}
        self.positions = {}

    def at(self, match, radius):
        phase = self.archive.phase_by_node.get(match.node)
        scope = match.channel, phase
        if scope not in self.scopes:
            rows = [message for message in self.archive.index.by_channel[match.channel]
                    if self.archive.phase_by_node.get(message.node) == phase]
            self.scopes[scope] = rows
            self.positions.update({item.node: i for i, item in enumerate(rows)})
        rows = self.scopes[scope]
        at = self.positions[match.node]
        return rows[max(0, at - radius):at + radius + 1]


def match_context(matches, windows, visible, render, count, budget, *, radius=2, limit=10):
    """Read original neighborhoods without omitting the ranked match that opened them."""
    if budget <= 0 or limit <= 0:
        return "", set()
    blocks, included = [], set(visible)
    shown, matched = set(), set()
    for match in matches:
        if len(matched) >= limit:
            break
        neighbors = windows.at(match, radius)
        entries = [item for item in neighbors if item.node not in included or item.node == match.node]
        if not entries:
            continue
        if match.node in shown:
            matched.add(match.node)
            continue
        header = f"Search match: {match.node}"
        block = "\n\n".join([header, *(render(item) for item in entries)])
        candidate = "\n\n".join([*blocks, block])
        if count(candidate) > budget:
            block = "\n\n".join((header, render(match)))
            if count("\n\n".join([*blocks, block])) > budget:
                continue
            entries = [match]
        added = {item.node for item in entries}
        matched.add(match.node)
        included.update(added)
        shown.update(added)
        blocks.append(block)
    return "\n\n".join(blocks), shown
