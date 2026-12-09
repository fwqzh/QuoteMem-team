"""Read complete authorized discussion scopes under a source-token budget."""


def render_phase(episode):
    header = f"Room: {episode.channel}\nPhase: {episode.phase}\nTopic: {episode.topic}"
    originals = [f"[{m.node} / {m.timestamp} / {m.author} ({m.role})]\n{m.text}" for m in episode.messages]
    return "\n\n".join([header, *originals])


def select_phases(scopes, sizes, *, budget, limit):
    """Select whole scopes in rank order, skipping any that cannot fit."""
    chosen = []
    remaining = budget
    for key in dict.fromkeys(scopes):
        if len(chosen) >= limit:
            break
        size = sizes[key]
        if size <= remaining:
            chosen.append(key)
            remaining -= size
    return chosen
