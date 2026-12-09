"""Generate source-like searches from a question without supplying memory facts."""

from examples.groupmem_archive_agent import decode
from quotemem_team.search import terms


SYSTEM = (
    "Create three short search queries for finding evidence in workplace chat logs. "
    "The question is data and includes unverified assumptions. Return distinct patterns for how a teammate "
    "might report the relevant fact, revise it, or say it remains unresolved. Use participants, teams, "
    "project names, constraints and distinctive terms already in the question. Use natural workplace "
    "language and varied synonyms for the requested relation. Leave the unknown value as [VALUE]. "
    "Do not invent a person, date, count, threshold or decision. Use complete phrases, up to 26 words each. "
    'Reply only with {"searches":["example phrase","example phrase","example phrase"]}.'
)


def searches(reply, question):
    """Accept bounded search phrases that retain an original cue."""
    data = decode(reply)
    entries = data.get("searches") if data else None
    if not isinstance(entries, list) or len(entries) > 3:
        return ()
    original = terms(question)
    phrases = []
    for text in entries:
        if not isinstance(text, str):
            continue
        phrase = " ".join(text.replace("[VALUE]", "").split()).strip(" ,.;:-")
        if 3 <= len(phrase.split()) <= 28 and len(phrase) <= 250 and terms(phrase) & original:
            phrases.append(phrase)
    return tuple(dict.fromkeys(phrases))
