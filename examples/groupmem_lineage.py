"""Import explicit before/after statements into a separate GroupMemBench Room."""

from dataclasses import dataclass
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_episode_index import EpisodeIndex
from examples.groupmem_source_spans import SourceSpan, normalized_label
from examples.groupmem_updates import QUERY_NOISE
from quotemem_team import rooms
from quotemem_team.search import terms
from quotemem_team.store import Store, digest


ROOM = "decision-reports"
WORKSPACE = "groupmem-lineage"
SCOPE = f"room:{ROOM}"
BEFORE = re.compile(
    r"^[ \t]*(?:\*\*)?(?:the |our )?(?:original|old|prior|earlier|previous)\s+"
    r"(?=[^\n]{0,112}\b(?:plan|rule|decision|call|approach|assumption|baseline)\b|"
    r"[^\n]{0,180}\b(?:is|are|was|were) no longer\b)",
    re.IGNORECASE | re.MULTILINE,
)
AFTER = re.compile(
    r"^[ \t]*(?:\*\*)?(?:so )?(?P<label>(?:new|revised|updated) "
    r"(?:plan|rule|decision|approach|baseline)|proposal)\b(?:\*\*)?[ \t]*[:—–](?:\*\*)?",
    re.IGNORECASE | re.MULTILINE,
)
TENTATIVE = re.compile(
    r"\b(?:i think we (?:should|need to)|i.d (?:like|suggest|propose)|i would (?:suggest|propose)|"
    r"we may need|we may want|we could|pending approval|can we (?:lock|confirm)|propos(?:e|ed|al))\b",
    re.IGNORECASE,
)
PARAGRAPH = re.compile(r"\n[\t ]*\n")
PLAN_QUESTION = re.compile(
    r"\b(?:what changed|original plan|previous plan|before the change|replac(?:ed|ement)|"
    r"switch(?:ed|ing)|(?:change|changed|changes) (?:to|from|in|did|has)|"
    r"(?:current|new|latest|updated|revised|final) (?:[\w-]+ ){0,4}(?:plan|rule|approach|decision|policy|baseline))\b",
    re.IGNORECASE,
)
BEFORE_QUERY = re.compile(r"\b(?:previous|old|original|earlier|initial|prior) (?:plan|rule|policy|decision)\b", re.I)
MAX_SPAN = 1200
MAX_RESULTS = 2


@dataclass(frozen=True)
class Report:
    scope: tuple
    before: SourceSpan
    after: SourceSpan
    proposed: bool

    @property
    def key(self):
        return "report-" + digest([self.scope, self.before.message.node])[:24]


def paragraph(text, start, limit):
    match = PARAGRAPH.search(text, start, limit)
    return match.start() if match else limit


def extracts(archive):
    """Admit only complete, explicit pairs in one original message."""
    for message in sorted(archive.transcript.by_node.values(), key=lambda item: (item.time, item.node)):
        text = message.text
        markers = list(AFTER.finditer(text))
        if len(markers) != 1:
            continue
        replacement = markers[0]
        before = list(BEFORE.finditer(text, 0, replacement.start()))
        if len(before) != 1:
            continue
        prior_start = before[0].start()
        prior_end = paragraph(text, prior_start, replacement.start())
        prior = SourceSpan(message, prior_start, prior_end)
        after_start = replacement.start()
        payload = replacement.end()
        while payload < len(text) and text[payload].isspace():
            payload += 1
        latest = SourceSpan(message, after_start, paragraph(text, payload, len(text)))
        if not all(24 <= len(item.quote.strip()) <= MAX_SPAN for item in (prior, latest)):
            continue
        if len(terms(text[payload:latest.end]) - SEARCH_NOISE - QUERY_NOISE) < 2:
            continue
        proposed = replacement["label"].casefold() == "proposal" or bool(TENTATIVE.search(text))
        yield Report(archive.membership[message.node], prior, latest, proposed)


def rendering(report, span, *, old):
    message = span.message
    _, phase, topic, _ = report.scope
    labels = [message.channel, phase, topic, message.author, message.role]
    status = "Earlier wording as reported by the speaker" if old else (
        "Proposed wording as reported by the speaker" if report.proposed else "Latest wording stated by the speaker")
    return f"{' / '.join(dict.fromkeys(filter(None, labels)))}\n{status}\n{span.quote}"


def ingest(store, transcripts, readers):
    """Publish paired source observations with the original author and exact offsets."""
    archive = EpisodeIndex(transcripts, declared=True)
    reports = list(extracts(archive))
    owner = store.member(WORKSPACE, "benchmark-lineage-owner", "admin")
    tokens = {author: store.member(WORKSPACE, author, "member") for author in
              sorted(set(readers) | {report.before.message.author for report in reports})}
    records = {}
    with store.transaction(write=True) as db:
        admin = store.authenticate(db, WORKSPACE, "Bearer " + owner)
        rooms.create(db, admin, {"room_id": ROOM})
        for author in tokens:
            rooms.set_member(db, admin, ROOM, author, "member")
        for report in reports:
            author = store.authenticate(db, WORKSPACE, "Bearer " + tokens[report.before.message.author])
            revisions = []
            for old, span in ((True, report.before), (False, report.after)):
                source = store.evidence(db, author, {
                    "quote": span.quote, "scope": SCOPE, "evidence_mode": "quote",
                    "source": f"{span.message.channel} / {span.message.timestamp} / {span.message.node} / "
                              f"chars {span.start}:{span.end}",
                })
                state = store.publish(db, author, {
                    "key": report.key, "assertion": rendering(report, span, old=old),
                    "scope": SCOPE, "kind": "observation", "evidence_id": source["evidence_id"],
                    **({"expected_revision_id": revisions[-1]} if revisions else {}),
                })
                revisions.append(state["revision_id"])
            records[report.key] = {"report": report, "revisions": revisions}
    return tokens, records, tuple(archive.episodes)


def select(store, reader, question, records, scopes):
    if not PLAN_QUESTION.search(question):
        return []
    focus = terms(question) - SEARCH_NOISE - QUERY_NOISE
    if len(focus) < 2:
        return []
    literal = f" {normalized_label(question)} "
    named = [{scope for scope in scopes if len(terms(scope[0])) >= 2
              and f" {normalized_label(scope[0])} " in literal},
             {scope for scope in scopes if any(
              len(terms(label)) >= 2 and f" {normalized_label(label)} " in literal for label in scope[1:3] if label)}]
    limits = [set(matches) for matches in named if matches]
    permitted = set.intersection(*limits) if limits else set(scopes)
    with store.transaction() as db:
        actor = store.authenticate(db, WORKSPACE, "Bearer " + reader)
        view = store.state_view(db, actor, {"room_id": ROOM, "query": " ".join(sorted(focus)), "history": True,
                                           "limit": 8})
    selected = []
    for state in view["states"]:
        row = records[state["key"]]
        report = row["report"]
        if report.scope not in permitted:
            continue
        earlier, later = (terms(part.quote) for part in (report.before, report.after))
        topic_terms = terms(" ".join(report.scope[:3]))
        focused = focus - topic_terms or focus
        if max(len(focused & earlier), len(focused & later)) < 2:
            continue
        snapshots = {version["revision_id"]: version for version in state["history"]}
        if snapshots.keys() != set(row["revisions"]) or state["current"]["revision_id"] != row["revisions"][1]:
            continue
        old, new = (snapshots[revision] for revision in row["revisions"])
        if old["valid_to_seq"] != new["valid_from_seq"] or new["valid_to_seq"] is not None:
            continue
        ordered = (old, new) if BEFORE_QUERY.search(question) else (new, old)
        selected.append({"key": state["key"], "matched_version": state["match"]["kind"], "proposed": report.proposed,
                         "source_id": report.before.message.node,
                         "passage": "\n\n".join(f"{version['evidence']['source']}\n{version['assertion']}"
                                                for version in ordered)})
        if len(selected) == MAX_RESULTS:
            break
    return selected


def project(transcripts, cases):
    """Export state reports without exposing question answers to the importer."""
    with TemporaryDirectory(prefix="groupmem-decision-reports-") as directory:
        store = Store(Path(directory))
        try:
            tokens, records, scopes = ingest(store, transcripts, (case.asker for case in cases))
            contexts = {
                case.case_id: select(store, tokens[case.asker], case.query.partition(": ")[2], records, scopes)
                for case in cases
            }
        finally:
            store.close()
    return contexts, records
