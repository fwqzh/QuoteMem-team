"""Index explicit replacement proposals without assigning them authority."""

from dataclasses import dataclass
import re

from examples.groupmem_source_spans import SourceSpan
from examples.groupmem_updates import Message


REPLACEMENT = re.compile(
    r"^[ \t>*#-]*(?:"
    r"(?:new|updated|revised|replacement|proposed|alternative) "
    r"(?:plan|approach|path|proposal|control(?: path)?|rule|scope|decision|lock|process|workflow|policy|gate|contract)|"
    r"proposal|propose (?:a )?switch|do this instead|update (?:the )?(?:plan|contract|policy) to"
    r")[ \t*]*:[ \t*]*",
    re.I | re.M,
)
EARLIER = re.compile(
    r"\b(?:original(?:ly)?|previous(?:ly)?|earlier|prior|used to|no longer|instead of|"
    r"breaks (?:our|the)|doesn['’]t hold|revisit|(?:adjust|change|revise|replace) the (?:plan|rule|approach|decision))\b",
    re.I,
)
PIVOT = re.compile(
    r"(?im)(?:^[ \t>*#-]*(?:"
    r"(?:proposed|proposing|new|revised|adjusted|updated) (?:change|move|call|take|stance|split|requirement|proposal)|"
    r"(?:so )?chang(?:e|ing) (?:of )?plan|change|change to the prior decision|"
    r"my proposal(?: is)?|recommendation|recommend instead"
    r")[ \t*]*:[ \t*]*|"
    r"(?:^|[.!?]\s+|\n|[—–;]\s*)(?:that said,? |given (?:that|this),? )?"
    r"(?:so (?:i(?:['’]m| am) (?:changing|revising)|we(?:['’]re| are) (?:changing|revising)|"
    r"let['’]s|i(?:['’]d| would) (?:change|switch)|we should)|"
    r"instead[,]? (?:let['’]s|i suggest|i recommend|we should)|"
    r"let['’]s|proposing we|my proposal is|i propose (?:we|to)|i recommend (?:we|switching) )\b)"
)
COUNTEREVIDENCE = re.compile(
    r"\b(?:won['’]t hold|breaks? (?:the|our|that)|no longer viable|too (?:brittle|narrow|broad)|"
    r"rather than|(?:old|existing) [\w -]{1,75} (?:misses|would miss|would break|would block)|"
    r"caus(?:es|ed|ing) (?:duplicate|missed|delayed|incorrect)|would (?:break|invalidate|lead to))\b",
    re.I,
)
PARAGRAPH = re.compile(r"\n[ \t]*\n|\Z")
MIN_BODY_LENGTH = 20
MAX_PREVIOUS = 800
MAX_REPLACEMENT = 550


@dataclass(frozen=True)
class RevisionDocument:
    background: SourceSpan
    replacement: SourceSpan

    @property
    def message(self):
        return self.replacement.message

    def keys(self, scope):
        """Keep background and replacement available as separate search views."""
        metadata = ". ".join(dict.fromkeys(
            label for label in (self.message.channel, scope.phase, scope.topic) if label
        ))
        before = self.background.quote
        after = self.replacement.quote
        return (
            f"{metadata}. {before}",
            f"{metadata}. {after}",
            f"{metadata}. {after[:235]} Earlier plan: {before[-270:]}",
        )


def replacement_document(message: Message, *, discourse=False) -> RevisionDocument | None:
    """Pair a replacement with the earlier plan or a problem described in its own message."""
    text = message.text
    candidates = list(REPLACEMENT.finditer(text))
    if discourse:
        candidates.extend(PIVOT.finditer(text))
    for heading in candidates:
        context = max(0, heading.start() - MAX_PREVIOUS)
        before = text[context:heading.start()]
        reference = EARLIER.search(before)
        if reference is None and discourse:
            reference = COUNTEREVIDENCE.search(before)
        if reference is None:
            continue
        block_start = before.rfind("\n\n", 0, reference.start())
        context += block_start + 2 if block_start >= 0 else 0
        end = PARAGRAPH.search(text, heading.end()).start()
        end = min(end, heading.end() + MAX_REPLACEMENT)
        if len(text[heading.end():end].strip()) < MIN_BODY_LENGTH:
            continue
        return RevisionDocument(
            SourceSpan(message, context, heading.start()),
            SourceSpan(message, heading.start(), end),
        )
    return None
