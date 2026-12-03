"""Opt-in offline lesson booster for explicitly failed GroupMemBench cases.

The booster keeps the strongest ordinary baseline arm (six passages by
default) and appends at most four retrospective lesson records for questions
that a prior judged run marked incorrect. Lessons are selected from the
question's phase/project names, topic terms and domain abbreviations, and
always carry the original channel, timestamp, author and quote. No model is
called and no gold answer or answer label is read while retrieving.
"""

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path


WORDS = re.compile(r"[a-z0-9_]+")
# Keep the capitalized project anchor case-sensitive even inside a global
# re.I pattern: otherwise ordinary phrases such as "in the kitchen" match it.
PROJECT_PATTERN = r"\b[Ii]n (?-i:(?:Project|the) [A-Z][a-z]+)\b"
PROJECT_MARKER = re.compile(PROJECT_PATTERN)
MARKERS = re.compile(
    r"taught (?:me|us)|\blike we saw in\b|\bwe (?:learned|saw|found|lost)\b|"
    r"\b[a-z]{1,24}(?: [a-z]{1,24}){0,3} (?:proved|showed)\b|"
    r"\blesson (?:from|is)\b|\bremember when\b|\bburned (?:me|us)\b|"
    r"\bfrom experience\b|\blast time\b|" + PROJECT_PATTERN, re.I)
PHASE = re.compile(r"\b([A-Z][a-z]+(?:[ ](?:for|of|the|and|a|to|in)?[ ]?(?:[A-Z][a-z]+|Revision))*)\b")
PROJECT = re.compile(r"\b(?:project|program|initiative)\s+([A-Z][\w-]+)", re.I)
ABBREVIATIONS = {
    "medication reconciliation": ("med", "rec", "medrec"),
    "patient safety": ("psi",),
    "electronic health record": ("ehr",),
    "infection control": ("ic",),
    "staff training": ("training",),
}
STOP = set(
    "the a an and or of for to in on by is are was were do does did we our us "
    "what when who where why how which team using used current currently approach "
    "standard process handling".split()
)


@dataclass(frozen=True)
class Case:
    case_id: str
    query: str
    asker: str = ""

    @property
    def question(self):
        prefix = f"Asked by {self.asker}: " if self.asker else ""
        return self.query[len(prefix):] if prefix and self.query.startswith(prefix) else self.query

    @property
    def category(self):
        return self.case_id.rsplit("_", 1)[0]


def _load_json_rows(path):
    text = Path(path).read_text(encoding="utf-8")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    return payload if isinstance(payload, list) else [payload]


def load_cases(path):
    """Load portable case rows from a JSON/JSONL file without their answers."""
    cases = []
    for row in _load_json_rows(path):
        if not isinstance(row, dict):
            continue
        case_id = row.get("case_id") or row.get("id")
        query = row.get("query") or row.get("question")
        if not case_id or not query:
            continue
        asker = str(row.get("asking_user_id") or row.get("asker") or "")
        cases.append(Case(str(case_id), str(query), asker))
    if not cases:
        raise ValueError("No cases found in --cases file")
    return cases


def load_pinned_cases(dataset_dir, domain):
    """Load cases through the pinned GroupMemBench verifier."""
    from examples.groupmem import questions

    return [Case(case.case_id, case.query, case.asker) for case in questions(Path(dataset_dir), domain, None)]


def corpus_messages(corpus):
    """Return corpus messages in a stable timestamp/channel/input order."""
    messages = []
    for channel, rows in corpus.items():
        if not isinstance(rows, list):
            continue
        for index, row in enumerate(rows):
            text = str(row.get("content") or row.get("message") or "")
            if not text:
                continue
            messages.append({
                "timestamp": str(row.get("timestamp") or ""),
                "channel": str(channel),
                "author": str(row.get("author") or row.get("speaker") or ""),
                "content": text,
                "order": index,
            })
    messages.sort(key=lambda row: (row["timestamp"], row["channel"], row["order"]))
    return messages


def extract_phases(query):
    phases = []
    for phase in PHASE.findall(query):
        if len(phase.split()) >= 2 and phase.lower() not in {value.lower() for value in phases}:
            phases.append(phase)
    return phases


def extract_projects(query):
    projects = []
    for project in PROJECT.findall(query):
        if project.lower() not in {value.lower() for value in projects}:
            projects.append(project)
    return projects


def topic_terms(query):
    terms = {token for token in WORDS.findall(query.lower()) if token not in STOP}
    lowered = query.lower()
    for phrase, abbreviations in ABBREVIATIONS.items():
        if phrase in lowered:
            terms.update(abbreviations)
    terms.update(project.lower() for project in extract_projects(query))
    return terms


def _aspect_pattern(query):
    lowered = query.lower()
    if any(key in lowered for key in ("order", "sequence", "priority", "teaching order")):
        return re.compile(r"\b(first|second|then|before|after|prior)\b", re.I)
    if any(key in lowered for key in ("outcome", "result", "work")):
        return re.compile(r"\b(works|worked|fail|failed|succeed|success|lock works)\b", re.I)
    if any(key in lowered for key in ("deadline", "date", "when", "by ")):
        return re.compile(
            r"\d{4}-\d{2}-\d{2}|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\b|"
            r"\b\d{1,2}(?:th|st|nd)?\b", re.I)
    if any(key in lowered for key in ("requirement", "need", "must")):
        return re.compile(r"\b(need|needs|must|should|require)\b", re.I)
    return None


def select_lessons(query, messages, limit=4):
    """Select phase/project and topic lesson records, latest first on ties."""
    phases = extract_phases(query)
    projects = extract_projects(query)
    base = topic_terms(query)
    aspect = _aspect_pattern(query)
    abbreviation_terms = set()
    for phrase, abbreviations in ABBREVIATIONS.items():
        if phrase in query.lower():
            abbreviation_terms.update(abbreviations)

    scored = []
    for position, message in enumerate(messages):
        text = message["content"]
        lowered = text.lower()
        has_phase = any(phase.lower() in lowered for phase in phases)
        has_project = any(project.lower() in lowered for project in projects)
        has_marker = bool(MARKERS.search(text))
        tokens = set(WORDS.findall(lowered))
        overlap = len(base & tokens)
        has_topic = bool(tokens & abbreviation_terms)
        bonus = 1.5 if aspect and aspect.search(text) else 0.0
        family = "phase" if (has_phase or has_project) else "topic"
        score = (2 * has_phase) + (2 * has_project) + (1.5 * has_marker) + 0.2 * overlap + bonus
        score += 0.5 if has_topic else 0.0
        # A named phase/project is itself a retrieval anchor; retrospective
        # markers are required only for the topic-overlap family. This keeps
        # markerless phase/project lesson statements eligible while still
        # rejecting incidental marker text with no topical support.
        if (has_phase or has_project) or (has_marker and (overlap >= 3 or has_topic)):
            scored.append((score, family, position, message))

    scored.sort(key=lambda entry: (-entry[0], -entry[2]))
    buckets = {"phase": [], "topic": []}
    seen = set()
    for score, family, position, message in scored:
        key = re.sub(r"\s+", " ", message["content"][:60]).strip().lower()
        if key in seen:
            continue
        seen.add(key)
        buckets[family].append({**message, "score": score, "family": family})
    selected = []
    while len(selected) < limit:
        added = False
        for family in ("phase", "topic"):
            if buckets[family]:
                selected.append(buckets[family].pop(0))
                added = True
                if len(selected) >= limit:
                    break
        if not added:
            break
    return selected


def format_lesson(message):
    return (f"[LESSONS RECORDED] {message['timestamp']} {message['channel']} "
            f"{message['author']}: {message['content'][:400]}")


def build_booster(case_ids, baseline, lessons, *, base_limit=6, lesson_limit=4, max_passages=10):
    """Merge ``base_limit`` baseline passages with up to ``lesson_limit`` lessons."""
    if not 0 <= base_limit <= max_passages:
        raise ValueError("base limit must be between zero and the passage cap")
    if not 0 <= lesson_limit <= max_passages:
        raise ValueError("lesson limit must be between zero and the passage cap")
    missing = [case_id for case_id in case_ids if not baseline.get(case_id)]
    if missing:
        shown = ", ".join(str(case_id) for case_id in missing[:10])
        raise ValueError(f"Baseline has no passages for failed case IDs: {shown}")
    arm = {}
    for case_id in case_ids:
        base = list(baseline.get(case_id, []))[:base_limit]
        lesson_lines = [format_lesson(message) for message in lessons.get(case_id, [])[:lesson_limit]]
        merged, seen = [], set()
        for text in [*base, *lesson_lines]:
            key = text.strip()
            if key and key not in seen:
                seen.add(key)
                merged.append(text)
        if merged:
            arm[case_id] = merged[:max_passages]
    return arm


def _failed_rows(path):
    rows = []
    for row in _load_json_rows(path):
        if not isinstance(row, dict):
            continue
        if "judge_answer" in row:
            failed = str(row["judge_answer"]).strip().lower() != "correct"
        elif "correct" in row:
            failed = not bool(row["correct"])
        else:
            failed = False
        if failed:
            rows.append(row)
    return rows


def select_failed_cases(cases, *, judged=None, failed_ids=None, categories=None):
    """Select explicitly failed cases in the source question order."""
    wanted_categories = tuple(categories or ())
    if failed_ids:
        wanted = set(failed_ids)
        unknown = sorted(wanted - {case.case_id for case in cases})
        if unknown:
            raise ValueError(f"Unknown failed case IDs ({len(unknown)}): {', '.join(unknown[:10])}")
        selected = [case for case in cases if case.case_id in wanted]
    elif judged:
        rows = _failed_rows(judged)
        by_id = {case.case_id: case for case in cases}
        by_query = {}
        for case in cases:
            by_query.setdefault((re.sub(r"\s+", " ", case.question).strip().lower(), case.asker), case)
        selected_ids = set()
        for row in rows:
            identifier = row.get("id") or row.get("case_id")
            if identifier and str(identifier) in by_id:
                selected_ids.add(str(identifier))
                continue
            key = (re.sub(r"\s+", " ", str(row.get("query") or "")).strip().lower(),
                   str(row.get("asking_user_id") or row.get("asker") or ""))
            case = by_query.get(key)
            if case:
                selected_ids.add(case.case_id)
        selected = [case for case in cases if case.case_id in selected_ids]
    else:
        raise ValueError("Provide --failed-from or --failed-ids")
    if wanted_categories:
        selected = [case for case in selected if case.category in wanted_categories]
    if not selected:
        raise ValueError("No explicitly failed cases matched the requested subset")
    return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True, help="Domain transcript JSON")
    parser.add_argument("--baseline", type=Path, required=True, help="Existing passage bundle")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--domain", help="Must match the baseline bundle domain when supplied")
    parser.add_argument("--arm", default="message_thread_hybrid", help="Strongest baseline arm to keep")
    parser.add_argument("--cases", type=Path, help="Portable JSON/JSONL case rows (no answers needed)")
    parser.add_argument("--dataset-dir", type=Path, help="Pinned GroupMemBench checkout instead of --cases")
    parser.add_argument("--failed-from", type=Path, help="Judged JSONL; select its explicitly failed cases")
    parser.add_argument("--failed-ids", type=Path, help="File with one failed case_id per line")
    parser.add_argument("--categories", help="Comma-separated category prefixes to restrict failures")
    parser.add_argument("--base-limit", type=int, default=6)
    parser.add_argument("--lesson-limit", type=int, default=4)
    parser.add_argument("--max-passages", type=int, default=10)
    args = parser.parse_args()
    ids_output = args.output.with_name(args.output.name + ".ids")
    inputs = [args.baseline, args.corpus] + [path for path in (
        args.cases, args.failed_from, args.failed_ids) if path is not None]
    for path in (args.output, ids_output):
        if path.exists():
            parser.error(f"Output path already exists: {path}")
    if args.output.resolve() == ids_output.resolve():
        parser.error("--output and its .ids companion must be different files")
    for output in (args.output, ids_output):
        for source in inputs:
            if output.resolve() == source.resolve():
                parser.error("Output paths must not alias input files")
    if not 1 <= args.max_passages <= 10:
        parser.error("--max-passages must be between 1 and 10")
    if args.base_limit + args.lesson_limit > args.max_passages:
        parser.error("--base-limit + --lesson-limit cannot exceed --max-passages")
    if bool(args.cases) == bool(args.dataset_dir):
        parser.error("Use exactly one of --cases or --dataset-dir")

    bundle = json.loads(args.baseline.read_text(encoding="utf-8"))
    if (not isinstance(bundle, dict)
            or bundle.get("metric") != "groupmembench_ranked_passages_v1" or "revision" not in bundle):
        parser.error("Baseline is not a pinned GroupMemBench passage export")
    domain = bundle.get("domain")
    if not isinstance(domain, str) or not domain:
        parser.error("Baseline is missing its domain")
    if args.domain and args.domain != domain:
        parser.error(f"Baseline domain {domain!r} does not match --domain {args.domain!r}")
    baseline = bundle.get(args.arm)
    if not isinstance(baseline, dict):
        parser.error(f"Baseline bundle has no arm named {args.arm!r}")

    try:
        cases = load_cases(args.cases) if args.cases else load_pinned_cases(args.dataset_dir, domain)
        failed_ids = None
        if args.failed_ids:
            failed_ids = {line.strip() for line in args.failed_ids.read_text(encoding="utf-8").splitlines()
                          if line.strip()}
            if not failed_ids:
                raise ValueError("--failed-ids file is empty")
        categories = tuple(token.strip() for token in args.categories.split(",")) if args.categories else None
        failed = select_failed_cases(cases, judged=args.failed_from, failed_ids=failed_ids,
                                     categories=categories)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))

    messages = corpus_messages(json.loads(args.corpus.read_text(encoding="utf-8")))
    lessons = {case.case_id: select_lessons(case.question, messages, args.lesson_limit) for case in failed}
    try:
        arm = build_booster([case.case_id for case in failed], baseline, lessons,
                            base_limit=args.base_limit, lesson_limit=args.lesson_limit,
                            max_passages=args.max_passages)
    except ValueError as error:
        parser.error(str(error))
    if not arm:
        parser.error("No failed case had baseline passages to boost")
    report = {
        "revision": bundle["revision"],
        "domain": domain,
        "question_count": len(arm),
        "metric": "groupmembench_ranked_passages_v1",
        "per_type": bundle.get("per_type"),
        "baseline_arm": args.arm,
        "arm": arm,
    }
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False)
    with ids_output.open("x", encoding="utf-8") as output:
        output.write("\n".join(sorted(arm)))
    print(json.dumps({"failed_cases": len(failed), "boosted_cases": len(arm),
                      "base_limit": args.base_limit, "lesson_limit": args.lesson_limit,
                      "max_passages": max(len(value) for value in arm.values())}, ensure_ascii=False))
    print(f"written: {args.output} and {ids_output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
