"""Query understanding from question text only.

This module is the deployment-facing replacement for benchmark category IDs.
It never reads options, gold answers, reference evidence, or an ID-derived
category. Callers use :func:`classify` for routing, :func:`entities` for mild
query hints, and :func:`asker` to locate a named requester. IDs remain useful
for joins, subset selection, and result statistics outside this module.
"""

import re


INTENTS = (
    ("temporal", re.compile(
        r"how (?:long|much time|many days|many weeks|many months)|"
        r"how many (?:working days|work ?days|business days|person[- ]days)|"
        r"total (?:actual )?(?:work ?hours|work ?days|person[- ]days|effort)|"
        r"person[- ]days|working days|work ?days|business days|"
        r"\b(?:duration|elapsed|timespan|time span)\b|"
        r"(?:took|lasted|lasting) \d|"
        r"when (?:did|was|were|will)|deadline|by (?:what date|which date)", re.I)),
    ("persona", re.compile(
        r"help me (?:draft|write|compose)|on behalf of|^[IL] \(", re.I | re.M)),
    ("experience", re.compile(
        r"\blesson|what did we learn|taught us|from experience|"
        r"best practice|retrospective", re.I)),
    ("policy", re.compile(
        r"current (?:approach|policy|process|plan|state|status)|"
        r"latest|most recent|now using|currently|"
        r"\b(?:policy|rule|requirement|guideline|standard)\b|"
        r"emergency(?:[ _]level| module)|alarm processing module|"
        r"are we (?:still )?using|switch(?:ed)? (?:to|from)|replaced|"
        r"how should|what should|how do (?:we|i|you) (?:handle|process|deal)|"
        r"what(?:'s| is) the (?:right|correct|proper) (?:way|approach|step)", re.I)),
)

ASKER = re.compile(r"[IL] \(([^)]+)\)")
NAMED_ENTITY = re.compile(r"[\`'\"]([A-Za-z][\w &/-]{4,50})[\`'\"]")
QUESTION_KEYS = ("Q", "question")


def question_text(question):
    """Return the natural-language text from a string or QA-like mapping."""
    if isinstance(question, str):
        return question
    if isinstance(question, dict):
        for key in QUESTION_KEYS:
            value = question.get(key)
            if value is not None:
                return str(value)
        return ""
    return str(question or "")


def _text(value):
    return value if isinstance(value, str) else question_text(value)


def classify(value):
    """Return ``temporal``/``persona``/``experience``/``policy`` or ``lookup``.

    Only the question text is inspected. Category IDs, options, and gold
    answers cannot change the result.
    """
    text = _text(value)
    for name, pattern in INTENTS:
        if pattern.search(text):
            return name
    return "lookup"


def entities(value):
    """Quoted or bracketed-looking named entities from the question text."""
    return [match.group(1).strip() for match in NAMED_ENTITY.finditer(_text(value))][:4]


def asker(value):
    """Return the exact name in ``I (Name)`` style wording, else ``""``."""
    match = ASKER.search(_text(value))
    return match.group(1).strip() if match else ""


def intents(value):
    """All matching intent names in stable declaration order (diagnostics)."""
    text = _text(value)
    return [name for name, pattern in INTENTS if pattern.search(text)]
