"""Recover a single complete final JSON packet after model commentary."""

import json
import re

from examples.groupmem_archive_agent import decode


PACKET_START = re.compile(r'\{\s*"(?:answer|citations)"\s*:')


def final_packet(content):
    """Preserve the model's final answer verbatim and discard outside commentary."""
    if not isinstance(content, str) or len(content) > 70_000:
        return None
    try:
        original = decode(content)
    except (ValueError, RecursionError):
        return None
    if original is not None:
        return original
    decoder = json.JSONDecoder()
    for start in PACKET_START.finditer(content):
        try:
            value, stop = decoder.raw_decode(content, start.start())
        except (ValueError, RecursionError):
            continue
        if content[stop:].strip() not in ("", "```"):
            continue
        if (isinstance(value, dict) and isinstance(value.get("answer"), str)
                and value["answer"].strip() and isinstance(value.get("citations", []), list)):
            return value
    return None
