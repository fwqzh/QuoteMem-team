"""Opt-in offline policy-ledger replay bundle for EverMemBench ``U`` questions.

The builder is deterministic and model-free. It reads an existing plain
``window_neighbors`` replay bundle plus the matching QA/dialogue inputs, extracts
original policy statements from the scoped dialogue, and appends a bounded
``[POLICY LEDGER]`` block to the contexts of explicitly failed ``U`` questions
from a same-topic plain QA report. Every other ``U`` context is copied verbatim.

Eligibility is intentionally narrow: only report rows whose ``correct`` field is
the literal boolean ``false`` are eligible. A missing ``correct`` field, a gold
answer, or an answer label never makes a question a failure candidate, and no
gold answer is used for retrieval or inserted into a reader prompt.
"""

import argparse
import hashlib
import json
import re
from pathlib import Path

from examples.replay_reports import (dialogue_messages, plain_report, report_matches_qa,
                                     report_rows, validate_replay)

CATEGORY = "U"
MIN_TERM_OVERLAP = 2
MAX_RECORDS = 8
SNIPPET_CHARS = 300

TERM = re.compile(r"[a-z0-9_]+")
TECHNICAL_ID = re.compile(r"\b[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+\b")
POLICY = re.compile(
    r"\bVP_\d{3}\b|\bSG_[A-Z_]+\b|\bP0_[A-Z_]+\b|\bPROTOCOL_[A-Z_0-9]+\b|"
    r"\bpolicy\b|system-level rule|must enforce|must unconditionally|"
    r"validation polic|strategy dictionary|red line|emergency_level|"
    r"alarm processing module",
    re.I,
)
STOP = set(
    "the a an and or of for to in on by is are was were do does did with that this "
    "she he they it should would could how what when who where which any "
    "question following answer option options correct".split()
)

REPLAY_KEYS = ("dialogue_sha256", "reader_bytes", "export_arm")


def category(question):
    parts = str(question.get("id") or "").split("_")
    return parts[1] if len(parts) > 1 else ""


def question_terms(question):
    """Meaningful lower-case terms from the question text, never its gold."""
    text = str(question.get("Q") or question.get("question") or "").lower()
    return {token for token in TERM.findall(text) if len(token) > 3 and token not in STOP}


def option_technical_ids(question):
    """Technical identifiers visible in the question's options."""
    identifiers = set()
    for value in (question.get("options") or {}).values():
        identifiers.update(TECHNICAL_ID.findall(str(value)))
    return identifiers


def policy_messages(messages):
    """Original policy-marker messages from the scoped dialogue."""
    return [message for message in messages if POLICY.search(message["content"])]


def _record_snippet(message, snippet_chars, matched_ids=()):
    """A contiguous original source window that keeps the policy marker."""
    content = message["content"]
    if len(content) <= snippet_chars:
        return content
    match = next((hit for hit in TECHNICAL_ID.finditer(content) if hit.group() in matched_ids),
                 None) or POLICY.search(content)
    if match is None:
        return content[:snippet_chars]
    lead = max(0, min(80, snippet_chars - len(match.group())))
    start = max(0, match.start() - lead)
    start = min(start, len(content) - snippet_chars)
    return content[start:start + snippet_chars]


def select_policy_records(question, messages, *, limit=MAX_RECORDS,
                          snippet_chars=SNIPPET_CHARS, min_overlap=MIN_TERM_OVERLAP):
    """Rank policy records by exact technical-ID hits, then meaningful overlap.

    ID hits dominate the score; ties are broken deterministically by ID hits,
    term overlap and original source position (earliest first).
    """
    terms = question_terms(question)
    identifiers = option_technical_ids(question)
    candidates = []
    for message in messages:
        if not POLICY.search(message["content"]):
            continue
        content = message["content"]
        record_ids = set(TECHNICAL_ID.findall(content))
        matched_ids = identifiers & record_ids
        id_hits = len(matched_ids)
        overlap = len(terms & set(TERM.findall(content.lower())))
        if overlap < min_overlap and id_hits < 1:
            continue
        score = 4.0 * id_hits + 1.0 * overlap
        candidates.append({
            "score": score,
            "id_hits": id_hits,
            "overlap": overlap,
            "position": message["position"],
            "message": message,
            "snippet": _record_snippet(message, snippet_chars, matched_ids),
        })
    candidates.sort(key=lambda item: (-item["score"], -item["id_hits"],
                                      -item["overlap"], item["position"]))
    selected, seen = [], set()
    for candidate in candidates:
        key = re.sub(r"\s+", " ", candidate["snippet"]).strip().casefold()
        if key in seen:
            continue
        seen.add(key)
        selected.append(candidate)
        if len(selected) >= limit:
            break
    return selected


def format_policy_record(candidate):
    message = candidate["message"]
    return (f"[POLICY LEDGER] {message['timestamp']} {message['channel']} "
            f"{message['speaker']}: {candidate['snippet']}")


def fit_ledger(passages, records, budget):
    """Fit a ledger block by dropping low-ranked baseline passages first.

    The exact UTF-8 byte count includes the two-byte ``"\\n\\n"`` separators.
    Baseline passages are removed from the tail first; if the ledger alone still
    exceeds the budget, the lowest-ranked records are removed. No UTF-8 code
    point is split.
    """
    original = list(passages)
    baseline = list(original)
    ledger = list(records)
    while ledger:
        candidate = baseline + ["\n".join(ledger)]
        if len("\n\n".join(candidate).encode("utf-8")) <= budget:
            return candidate
        if baseline:
            baseline.pop()
        else:
            ledger.pop()
    return original


def failed_u_ids(report_path, qa_bytes, questions):
    """Literal boolean-false U IDs from a same-topic plain QA report."""
    payload, rows = report_rows(report_path)
    report_matches_qa(payload, rows, qa_bytes, questions)
    plain_report(payload)
    known = {str(question.get("id")) for question in questions}
    eligible = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        identifier = str(row.get("id") or "")
        if not identifier or identifier not in known:
            continue
        if row.get("correct") is False:
            eligible.add(identifier)
    return {identifier for identifier in eligible if category({"id": identifier}) == CATEGORY}


def build_bundle(qa_bytes, dialogue_bytes, baseline, report_path, *,
                 max_records=MAX_RECORDS, snippet_chars=SNIPPET_CHARS,
                 min_overlap=MIN_TERM_OVERLAP):
    """Return ``(subset_qa_bytes, replay_bundle)`` for the U policy arm."""
    if report_path is None:
        raise ValueError("--failed-from is required for the U policy arm")
    questions = json.loads(qa_bytes)
    if len({question["id"] for question in questions}) != len(questions):
        raise ValueError("Question IDs must be unique")
    if not 1 <= max_records <= MAX_RECORDS:
        raise ValueError("--max-records must be between 1 and 8")
    if not 1 <= snippet_chars <= SNIPPET_CHARS:
        raise ValueError("--snippet-chars must be between 1 and 300")
    if min_overlap < MIN_TERM_OVERLAP:
        raise ValueError("--min-overlap must be at least 2")
    contexts, budget = validate_replay(baseline, qa_bytes, dialogue_bytes, questions)
    eligible = failed_u_ids(report_path, qa_bytes, questions)
    target = [question for question in questions if category(question) == CATEGORY]
    missing = [question["id"] for question in target if question["id"] not in contexts]
    if missing:
        raise ValueError(f"Baseline replay is missing {len(missing)} {CATEGORY} contexts")
    for question in target:
        passages = contexts[question["id"]]
        if (not isinstance(passages, list) or any(not isinstance(text, str) for text in passages)
                or len("\n\n".join(passages).encode("utf-8")) > budget):
            raise ValueError(f"Baseline context for {question['id']} is invalid or over budget")

    messages = policy_messages(dialogue_messages(json.loads(dialogue_bytes)))
    output_contexts, modified, record_counts = {}, [], {}
    for question in target:
        identifier = question["id"]
        passages = contexts[identifier]
        if identifier not in eligible:
            output_contexts[identifier] = list(passages)
            continue
        records = select_policy_records(question, messages, limit=max_records,
                                        snippet_chars=snippet_chars, min_overlap=min_overlap)
        merged = fit_ledger(passages, [format_policy_record(record) for record in records], budget)
        output_contexts[identifier] = merged
        record_counts[identifier] = len(records)
        if merged != list(passages):
            modified.append(identifier)

    subset_bytes = json.dumps(target, ensure_ascii=False, indent=1).encode("utf-8")
    bundle = {key: baseline[key] for key in REPLAY_KEYS if key in baseline}
    bundle.update({
        "qa_sha256": hashlib.sha256(subset_bytes).hexdigest(),
        "questions": len(target),
        "export_arm": "policy_ledger",
        "contexts": output_contexts,
        "policy_ledger": {
            "category": CATEGORY,
            "source_qa_sha256": hashlib.sha256(qa_bytes).hexdigest(),
            "source_baseline_export_arm": baseline.get("export_arm"),
            "eligible_ids": sorted(eligible),
            "modified_ids": modified,
            "unchanged_ids": sorted(identifier for identifier in output_contexts if identifier not in modified),
            "record_counts": {key: record_counts[key] for key in sorted(record_counts)},
            "max_records": max_records,
            "snippet_chars": snippet_chars,
            "min_term_overlap": min_overlap,
            "note": ("Only literal boolean-false U IDs from the supplied plain report were "
                     "eligible; every other U context is copied verbatim."),
        },
    })
    return subset_bytes, bundle


def _preflight(args):
    outputs = (args.output, args.qa_output)
    inputs = (args.qa, args.dialogue, args.baseline, args.failed_from)
    for path in outputs:
        if path.exists():
            raise ValueError(f"Output path already exists: {path}")
        if not path.parent.is_dir():
            raise ValueError(f"Output parent directory does not exist: {path.parent}")
    if args.output.resolve() == args.qa_output.resolve():
        raise ValueError("--output and --qa-output must be different files")
    for output in outputs:
        for source in inputs:
            if output.resolve() == source.resolve():
                raise ValueError("Output paths must not alias input files")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qa", type=Path, required=True)
    parser.add_argument("--dialogue", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True,
                        help="Plain window_neighbors replay bundle from examples.evermem_evidence")
    parser.add_argument("--failed-from", type=Path, required=True,
                        help="Same-topic plain QA report; only literal boolean-false U IDs are eligible")
    parser.add_argument("--output", type=Path, required=True, help="New U-only replay bundle")
    parser.add_argument("--qa-output", type=Path,
                        help="Matching U-only QA subset (default: <output>-qa.json)")
    parser.add_argument("--max-records", type=int, default=MAX_RECORDS)
    parser.add_argument("--snippet-chars", type=int, default=SNIPPET_CHARS)
    parser.add_argument("--min-overlap", type=int, default=MIN_TERM_OVERLAP)
    args = parser.parse_args()
    if args.qa_output is None:
        args.qa_output = args.output.with_name(args.output.stem + "-qa.json")
    try:
        _preflight(args)
    except ValueError as error:
        parser.error(str(error))
    try:
        qa_bytes = args.qa.read_bytes()
        dialogue_bytes = args.dialogue.read_bytes()
        baseline = json.loads(args.baseline.read_bytes())
        subset_bytes, bundle = build_bundle(
            qa_bytes, dialogue_bytes, baseline, args.failed_from,
            max_records=args.max_records, snippet_chars=args.snippet_chars,
            min_overlap=args.min_overlap)
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as error:
        parser.error(str(error))
    with args.qa_output.open("xb") as output:
        output.write(subset_bytes)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(bundle, output, ensure_ascii=False)
    print(json.dumps({
        "questions": bundle["questions"],
        "eligible_ids": len(bundle["policy_ledger"]["eligible_ids"]),
        "modified_ids": len(bundle["policy_ledger"]["modified_ids"]),
        "records": sum(bundle["policy_ledger"]["record_counts"].values()),
        "reader_bytes": bundle["reader_bytes"],
    }, ensure_ascii=False))
    print(f"written: {args.qa_output} and {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
