"""Keep calendar reasoning with the main reader when reviewing disputed team facts."""

import re

from examples.groupmem_bridges import DATE_QUESTION
from examples.groupmem_guarded_reader import Decision, review_answer


TIME_REQUEST = re.compile(
    r"\b(?:how (?:long|soon|late|early|much time|many (?:business |calendar |working )?"
    r"(?:hours?|days?|weeks?|months?|years?))|"
    r"(?:which|what) (?:calendar |business |working )?(?:date|day|week|month|year|time)|"
    r"(?:due|target|completion|start|end) date|time ?frame)\b", re.I,
)


def calendar_request(question):
    return bool(DATE_QUESTION.search(question) or TIME_REQUEST.search(question))


def review_disputed_fact(question, asker, draft, alternatives, originals, call):
    if calendar_request(question):
        return Decision(draft)
    return review_answer(question, asker, draft, alternatives, originals, call)
