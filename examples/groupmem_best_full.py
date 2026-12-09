"""Evaluate the selective original reader with question-only interpretation on all 715 questions."""

import argparse
from decimal import Decimal
import fcntl
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

from examples.groupmem_question_contract import EVIDENCE_NOTE, SYSTEM, annotate_answer_request, interpret


def linked_input(path, source):
    if not path.exists():
        path.symlink_to(source)
    if path.resolve() != source.resolve():
        raise ValueError(f"Unexpected frozen benchmark input at {path}")


def build_replay(assets, output, budget):
    frozen = assets / "groupmem-main-52e2c3d-full-20261208"
    sys.path.insert(0, str(frozen))
    try:
        spec = importlib.util.spec_from_file_location("verified_selective_full", frozen / "run.py")
        base = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(base)
    finally:
        sys.path.remove(str(frozen))

    recorded = json.loads((frozen / "protocol.json").read_text())
    assert base.load("verified_previews_hash", base.COMPARISON / "run.py").sha(frozen / "previews.jsonl") == recorded[
        "file_hashes"][str(frozen / "previews.jsonl")]
    for name in ("prepare.py", "previews.jsonl"):
        linked_input(output / name, frozen / name)
    revision = output / "source-commit"
    current = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    if not revision.exists():
        revision.write_text(current + "\n")
    if revision.read_text().strip() != current:
        raise ValueError("Run the pinned benchmark commit to continue or audit this result")

    base.RUN, base.PRIOR_COST = output, budget
    base.CAP, base.TOTAL = Decimal("45"), Decimal("600")
    write = base.write
    grader = base.load("verified_pipeline_hash", base.COMPARISON / "run.py")

    def write_protocol(path, value, *, fixed=False):
        if path.name == "protocol.json":
            value.update(
                policy="selective original reads and validated question-only interpretation",
                question_interpretation_sha256=grader.digest(SYSTEM),
                answer_note_sha256=grader.digest(EVIDENCE_NOTE),
                full_roster=True,
            )
            for source in (Path(__file__), Path("examples/groupmem_question_contract.py")):
                value["file_hashes"][str(source.absolute())] = grader.sha(source)
        return write(path, value, fixed=fixed)

    base.write = write_protocol

    class FullReplay(base.Replay):
        def evaluate(self, case, call, *, audit=False):
            question = self.tasks[case][1]["question"]
            note = interpret(question, lambda *args: call(case, *args))

            def with_interpretation(key, stage, system, user, thinking, limit):
                if stage in {"answer", "answer_retry"}:
                    user = annotate_answer_request(question, user, note)
                return call(key, stage, system, user, thinking, limit)

            result = super().evaluate(case, with_interpretation, audit=audit)
            result["question_notes"] = note.render() if note else None
            return result

    return FullReplay(frozen / "tokenizer.zip")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget-ledger", type=Path, required=True)
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--workers", type=int, default=16, choices=range(1, 33))
    parser.add_argument("--audit", action="store_true")
    args = parser.parse_args()
    if not args.audit and args.key_file is None:
        parser.error("--key-file is required outside audit mode")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        replay = build_replay(args.assets.resolve(), output, args.budget_ledger.resolve())
        if args.audit:
            replay.audit()
            return 0
        return replay.live(args.key_file, args.workers, 715)


if __name__ == "__main__":
    raise SystemExit(main())
