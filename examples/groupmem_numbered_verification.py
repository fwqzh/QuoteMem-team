"""Reference candidate statements by number while preserving exact source quotes."""

import json
import re

from examples.groupmem_archive_agent import decode
from examples.groupmem_candidate_verification import SYSTEM, parse, request


NUMBERED_SYSTEM = SYSTEM.replace(
    '"claim":"exact fragment of the proposed answer"',
    '"claim":1',
) + (
    " The proposed answer is supplied as a numbered list of statements. In each witness, use the "
    "integer number of the decisive statement in its claim field. Do not copy or paraphrase that statement. "
    "Still copy the original message quote exactly from the source body."
)
BOUNDARY = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9@])|\n+")


def statements(answer):
    return tuple(part.strip() for part in BOUNDARY.split(answer) if part.strip())


def numbered_request(question, asker, answer, evidence):
    pieces = "\n".join(f"{index}. {part}" for index, part in enumerate(statements(answer), 1))
    return request(question, asker, pieces, evidence)


def parse_numbered(reply, answer, sources):
    data = decode(reply)
    if not data or not isinstance(entries := data.get("witnesses"), list) or len(entries) > 4:
        return None
    parts = statements(answer)
    witnesses = []
    for entry in entries:
        if not isinstance(entry, dict) or type(entry.get("claim")) is not int:
            return None
        position = entry["claim"]
        if not 1 <= position <= len(parts):
            return None
        # Use the original numbered text for the candidate-side claim reference.
        claim = parts[position - 1][:240].strip()
        witnesses.append({**entry, "claim": claim})
    return parse(json.dumps({**data, "witnesses": witnesses}), answer, sources)
