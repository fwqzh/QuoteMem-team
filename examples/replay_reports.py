"""Small shared readers for offline EverMem replay-bundle builders.

These helpers only read report aggregates and provenance. They never read gold
answers and never build model prompts.
"""

import hashlib
import json
import re
from pathlib import Path


def _score_entry(entry):
    if isinstance(entry, dict):
        correct, total = entry.get("correct"), entry.get("total", entry.get("questions"))
        if type(correct) is int and type(total) is int and total > 0 and 0 <= correct <= total:
            return {"correct": correct, "total": total, "accuracy": correct / total}
        for key in ("accuracy", "score", "percent", "ratio"):
            value = entry.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                accuracy = float(value)
                if accuracy > 1:
                    accuracy /= 100.0
                if 0 <= accuracy <= 1:
                    return {"correct": None, "total": None, "accuracy": accuracy}
    elif isinstance(entry, (int, float)) and not isinstance(entry, bool):
        accuracy = float(entry)
        if accuracy > 1:
            accuracy /= 100.0
        if 0 <= accuracy <= 1:
            return {"correct": None, "total": None, "accuracy": accuracy}
    elif isinstance(entry, str):
        fraction = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", entry)
        if fraction:
            correct, total = map(int, fraction.groups())
            if 0 <= correct <= total and total > 0:
                return {"correct": correct, "total": total, "accuracy": correct / total}
        percent = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*%\s*", entry)
        if percent:
            accuracy = float(percent.group(1)) / 100
            if 0 <= accuracy <= 1:
                return {"correct": None, "total": None, "accuracy": accuracy}
    return None


def category_score(report, category_name):
    """Return a ready category score, or ``None`` when the report has none."""
    if not isinstance(report, dict):
        return None
    for key in ("by_category", "categories", "category_scores", "per_category", "scores", "results"):
        container = report.get(key)
        if isinstance(container, dict):
            score = _score_entry(container.get(category_name))
            if score is not None:
                return score
    score = _score_entry(report.get(category_name))
    if score is not None:
        return score
    rows = report.get("answers")
    if isinstance(rows, list):
        correct = total = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = row.get("category")
            if not name:
                parts = str(row.get("id") or "").split("_")
                name = parts[1] if len(parts) > 1 else ""
            if name != category_name or not isinstance(row.get("correct"), bool):
                continue
            total += 1
            correct += int(row["correct"])
        if total:
            return {"correct": correct, "total": total, "accuracy": correct / total}
    return None


def report_rows(report_path):
    payload = json.loads(Path(report_path).read_bytes())
    if not isinstance(payload, dict):
        raise ValueError("Report must be a JSON object")
    rows = payload.get("answers", [])
    if not isinstance(rows, list):
        raise ValueError("Report answers must be a list")
    return payload, rows


def report_matches_qa(payload, rows, qa_bytes, questions):
    expected = hashlib.sha256(qa_bytes).hexdigest()
    reported = payload.get("qa_sha256")
    if reported is not None and reported != expected:
        raise ValueError("Report was produced for a different question file")
    if rows is not None:
        known = {question["id"] for question in questions}
        if not isinstance(rows, list):
            raise ValueError("Invalid baseline answer rows")
        seen = set()
        for row in rows:
            key = row.get("id") if isinstance(row, dict) else None
            if not isinstance(key, str) or key not in known or key in seen:
                raise ValueError("Baseline report contains unknown or duplicate answer IDs")
            seen.add(key)
    if reported is None and not rows:
        raise ValueError("Baseline report has no question-file provenance")


def plain_report(payload):
    if payload.get("duration_scaffold") or payload.get("annotate_dates"):
        raise ValueError("Report enabled temporal options; it is not a plain run")
    retrieval = payload.get("retrieval")
    if isinstance(retrieval, dict):
        if "source_grounded_questions" in retrieval:
            raise ValueError("Report used source-grounded augmentation; it is not a plain run")
        arm = str(retrieval.get("export_arm") or "").lower()
        if any(word in arm for word in ("policy", "style", "quote", "annotated")):
            raise ValueError("Report used a non-plain replay arm")
    if "policy_ledger" in payload or "style_profiles" in payload:
        raise ValueError("Report is not a plain run")


def validate_replay(baseline, qa_bytes, dialogue_bytes, questions, *, expected_arm="window_neighbors"):
    """Validate a replay bundle against the exact QA/dialogue inputs."""
    if not isinstance(baseline, dict):
        raise ValueError("Baseline replay bundle must be a JSON object")
    if baseline.get("qa_sha256") != hashlib.sha256(qa_bytes).hexdigest():
        raise ValueError("Baseline replay bundle was exported for a different QA file")
    if baseline.get("dialogue_sha256") != hashlib.sha256(dialogue_bytes).hexdigest():
        raise ValueError("Baseline replay bundle was exported for a different dialogue file")
    if expected_arm and baseline.get("export_arm") != expected_arm:
        raise ValueError(f"Baseline replay arm must be {expected_arm}")
    if baseline.get("questions") != len(questions):
        raise ValueError("Baseline replay coverage does not match the QA file")
    budget = baseline.get("reader_bytes")
    if type(budget) is not int or budget < 1:
        raise ValueError("Baseline replay has an invalid reader byte budget")
    contexts = baseline.get("contexts")
    if not isinstance(contexts, dict):
        raise ValueError("Baseline replay has no contexts object")
    return contexts, budget


def dialogue_messages(dialogue):
    """Flatten a dialogue file into a stable chronological message list."""
    messages = []
    for day_index, day in enumerate(dialogue if isinstance(dialogue, list) else []):
        if not isinstance(day, dict):
            continue
        date = str(day.get("date") or "")
        for channel, rows in (day.get("dialogues") or {}).items():
            if not isinstance(rows, list):
                continue
            for row_index, row in enumerate(rows):
                if not isinstance(row, dict):
                    continue
                content = str(row.get("dialogue") or row.get("content") or "")
                if not content:
                    continue
                index = row.get("message_index")
                try:
                    index = int(index)
                except (TypeError, ValueError):
                    index = 10 ** 9
                messages.append({
                    "timestamp": str(row.get("time") or date),
                    "date": date,
                    "channel": str(channel),
                    "speaker": str(row.get("speaker") or row.get("author") or ""),
                    "content": content,
                    "message_index": index,
                    "day": day_index,
                    "row": row_index,
                })
    messages.sort(key=lambda item: (item["timestamp"], item["day"], item["channel"],
                                    item["message_index"], item["row"]))
    for position, message in enumerate(messages):
        message["position"] = position
    return messages
