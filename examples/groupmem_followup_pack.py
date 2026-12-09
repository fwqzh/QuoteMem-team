"""Fit original follow-up evidence into a shared reader budget."""

from dataclasses import dataclass

from examples.groupmem_bridges import DATE_EVIDENCE, DATE_QUESTION, OWNER_EVIDENCE, OWNER_QUESTION, SEARCH_NOISE
from examples.groupmem_source_spans import MONTH_DATE, STARTS_WITH_REFERENCE, SourceSpan, spans
from examples.groupmem_updates import COMMIT, REVISION, TENTATIVE, update_query
from quotemem_team.search import terms


@dataclass(frozen=True)
class Excerpt:
    span: SourceSpan
    phase: str

    @property
    def scope(self):
        return self.span.message.channel, self.phase


def render(excerpts):
    """Render exact quotes with their offsets, authors, dates, and discussion scope."""
    if not excerpts:
        return ""
    scopes = dict.fromkeys(entry.scope for entry in excerpts)
    labels = {scope: number for number, scope in enumerate(scopes, 1)}
    directory = [f"S{number} | {channel} | {phase or '—'}" for (channel, phase), number in labels.items()]
    rows = []
    for entry in excerpts:
        span = entry.span
        item = span.message
        speaker = f"{item.author} ({item.role})" if item.role else item.author
        rows.append(
            f"[{item.node} / S{labels[entry.scope]} / {item.timestamp} / {speaker} / chars {span.start}:{span.end}]"
            f"\n{span.quote}"
        )
    return "\n".join(["Discussion scopes (channel | phase)", *directory, "Original follow-up excerpts", *rows])


def evidence_deck(archive, nodes, question, count, budget):
    """Give each ranked candidate one exact excerpt before extending any source."""
    if budget <= 0:
        return []
    query = terms(question) - SEARCH_NOISE
    weights = archive.transcript.term_weights
    date = bool(DATE_QUESTION.search(question))
    owner = bool(OWNER_QUESTION.search(question))
    current = update_query(question)

    def cues(text):
        return (
            bool(date and (DATE_EVIDENCE.search(text) or MONTH_DATE.search(text))),
            bool(owner and OWNER_EVIDENCE.search(text)),
            bool(current and (COMMIT.search(text) or REVISION.search(text)) and not TENTATIVE.search(text)),
        )

    selected, expansions = [], []
    for node in dict.fromkeys(nodes):
        item = archive.transcript.by_node[node]
        episode = archive.episodes[archive.membership[node]]
        focus = query - terms(f"{episode.channel} {episode.phase} {episode.topic}") or query
        pieces = spans(item)
        if not pieces:
            continue

        def strength(span):
            words = terms(span.quote)
            shared = sum(weights.get(word, 0) for word in sorted(words & focus))
            return shared + 1.4 * sum(cues(span.quote)), -span.start

        at = max(range(len(pieces)), key=lambda number: strength(pieces[number]))
        quote = pieces[at]
        compact = Excerpt(quote, episode.phase)
        if count(render([*selected, compact])) > budget:
            continue
        selected.append(compact)
        adjacent = []
        if at:
            adjacent.append(pieces[at - 1])
        if at + 1 < len(pieces):
            adjacent.append(pieces[at + 1])
        # A neighboring clause may name the referent or supply a missing date, actor, or commitment.
        current_cues = cues(quote.quote)
        current_words = terms(quote.quote)
        found = [part for part in adjacent if bool((focus - current_words) & terms(part.quote)) or
                 any(new and not old for new, old in zip(cues(part.quote), current_cues, strict=True)) or
                 (part.end < quote.start and STARTS_WITH_REFERENCE.search(quote.quote))]
        if found:
            other = max(found, key=strength)
            extended = SourceSpan(item, min(quote.start, other.start), max(quote.end, other.end))
            expansions.append((len(selected) - 1, Excerpt(extended, episode.phase)))

    for index, extended in expansions:
        trial = [*selected[:index], extended, *selected[index + 1:]]
        if count(render(trial)) <= budget:
            selected = trial
    return selected
