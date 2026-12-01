"""Run the published LongMemEval data with session and passage retrieval."""

import argparse
import json
import re
from dataclasses import replace
from pathlib import Path

from pydantic import TypeAdapter
from quotemem.bench.datasets import BenchmarkSource, load_dataset, read_source_json
from quotemem.bench.evaluation import Prediction, score_answer_alternatives

from examples.aml_single import answer_questions, write_json
from examples.benchmark_queries import merge_ranked, plan_queries


WORD = re.compile(r"[a-z0-9_]+")
STOP = frozenset("a an are as at be been by did do does for had has have how i in is it me my of on or the to was what when where which who will with would you your".split())


def words(text):
    return WORD.findall(text.casefold())


def ranked_indices(scores):
    return sorted(range(len(scores)), key=scores.__getitem__, reverse=True)


def window_turns(session, offsets):
    return sorted({
        index for offset in offsets for index in range(offset * 3, min(len(session.messages), offset * 3 + 4))
    })


def visible_passage(session, indices):
    text = f"Session date: {session.source_date}"
    ends = []
    previous = None
    for index in indices:
        message = session.messages[index]
        if previous is not None and index != previous + 1:
            text += "\n[Other turns omitted]"
        text += f"\n{message.role}: {message.content}"
        ends.append((message.message_id, len(text)))
        previous = index
    return text, ends


def pack(sessions, order, budget, offsets=None, *, turn_indices=None):
    entries = []
    for sid in order:
        session = sessions[sid]
        if turn_indices is not None:
            indices = turn_indices[sid]
        elif offsets is not None:
            indices = window_turns(session, offsets[sid][:2])
        else:
            indices = range(len(session.messages))
        entries.append(visible_passage(session, indices))
    allowance = [0] * len(entries)
    for position, index in enumerate(sorted(range(len(entries)), key=lambda i: len(entries[i][0]))):
        share = budget // (len(entries) - position)
        allowance[index] = min(share, len(entries[index][0]))
        budget -= allowance[index]
    return {
        "session_ids": [sessions[sid].session_id for sid in order],
        "contexts": [text[:limit] for (text, _), limit in zip(entries, allowance, strict=True)],
        "visible_message_ids": [ref for (_, ends), limit in zip(entries, allowance, strict=True)
                                for ref, end in ends if end <= limit],
    }


def focused_turns(turns, order, query, budget):
    from rank_bm25 import BM25Okapi

    documents = [(sid, index, text) for sid in order for index, text in enumerate(turns[sid])]
    strongest = ranked_indices(BM25Okapi([words(text) for _, _, text in documents]).get_scores(query))
    chosen = {sid: set() for sid in order}
    remaining = {sid: budget // len(order) for sid in order}
    for item in strongest:
        sid, index, text = documents[item]
        if index in chosen[sid] or len(chosen[sid]) >= 8:
            continue
        if len(text) + 24 <= remaining[sid]:
            chosen[sid].add(index)
            remaining[sid] -= len(text) + 24
    return {sid: sorted(indices) or [0] for sid, indices in chosen.items()}


def retrieve(case, top_k, budget, facets=None, *, focus=False):
    from rank_bm25 import BM25Okapi

    sessions = case.sessions
    turns = [[f"{m.role}: {m.content}" for m in s.messages] for s in sessions]
    full_text = ["\n".join(items) for items in turns]
    query = words(case.query)
    session_index = BM25Okapi([words(text) for text in full_text])
    baseline = ranked_indices(session_index.get_scores(query))
    passages = [(sid, offset, "\n".join(items[start:start + 4])) for sid, items in enumerate(turns)
                for offset, start in enumerate(range(0, len(items), 3))]
    passage_index = BM25Okapi([words(text) for _, _, text in passages])

    def fusion(query_words, session_order):
        lex = [word for word in query_words if word not in STOP] or query_words
        passage_order = ranked_indices(passage_index.get_scores(lex))
        positions = {}
        for index in passage_order:
            sid, offset, _ = passages[index]
            positions.setdefault(sid, []).append(offset)
        passage_vote = {sid: rank for rank, sid in enumerate(positions, 1)}
        session_vote = {sid: rank for rank, sid in enumerate(session_order, 1)}
        fused = sorted(session_vote, key=lambda sid: (
            -(1 / (20 + session_vote[sid]) + 2 / (20 + passage_vote[sid])), sid,
        ))
        return fused, positions

    fused, positions = fusion(query, baseline)

    results = {"session_bm25": pack(sessions, baseline[:top_k], budget),
               "passage_fusion": pack(sessions, fused[:top_k], budget, positions)}
    if focus:
        order = fused[:top_k]
        filtered = [word for word in query if word not in STOP] or query
        selections = focused_turns(turns, order, filtered, budget)
        results["turn_focus"] = pack(sessions, order, budget, turn_indices=selections)
    if facets is not None:
        extra = []
        reserve = max(1, top_k * 3 // 5)
        supplemental_positions = {}
        for query_text in facets:
            facet_words = words(query_text)
            if facet_words:
                order, windows = fusion(facet_words, ranked_indices(session_index.get_scores(facet_words)))
                extra.append(order[:top_k])
                for sid in order[:top_k]:
                    supplemental_positions.setdefault(sid, windows[sid])
        merged = merge_ranked(fused, extra, limit=top_k, reserve=reserve)
        selected = {sid: supplemental_positions.get(sid, positions[sid]) for sid in merged}
        selected.update((sid, positions[sid]) for sid in fused[:reserve])
        results["facets_fusion"] = pack(sessions, merged, budget, selected)
        if focus:
            expanded = list(dict.fromkeys(word for phrase in [case.query, *facets]
                                          for word in words(phrase) if word not in STOP)) or query
            selections = focused_turns(turns, merged, expanded, budget)
            results["facets_turn_focus"] = pack(sessions, merged, budget, turn_indices=selections)
    return results


def evidence_report(cases, results, arm, *, turns=False):
    groups = {}
    for case, returned in zip(cases, results, strict=True):
        expected = set(case.evidence_message_ids if turns else case.evidence_session_ids)
        if case.is_abstention or not expected:
            continue
        selected = set(returned[arm]["visible_message_ids" if turns else "session_ids"])
        any_hit = bool(expected & selected)
        all_hit = expected <= selected
        for category in ("all", case.category):
            values = groups.setdefault(category, {"annotated": 0, "any": 0, "all": 0, "mean_recall": 0.0})
            values["annotated"] += 1
            values["any"] += any_hit
            values["all"] += all_hit
            values["mean_recall"] += len(expected & selected) / len(expected)
    for values in groups.values():
        values["mean_recall"] /= values["annotated"]
    return groups


def resume_answers(path, report, cases, arm, model):
    if path.name != f"{arm}-hypotheses.jsonl":
        raise ValueError("Previous answers must name the selected retrieval arm")
    previous = json.loads((path.parent / "report.json").read_text(encoding="utf-8"))
    fields = ("source_revision", "source_sha256", "variant", "case_count", "top_k", "context_chars")
    if any(previous[name] != report[name] for name in fields) or previous["arms"][arm]["answer_model"] != model:
        raise ValueError("Previous answers use different sources, settings, or reader model")
    allowed = {case.case_id for case in cases}
    predictions = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        ref = row["question_id"]
        if ref not in allowed or ref in predictions:
            raise ValueError("Invalid question coverage in previous answers")
        predictions[ref] = Prediction(case_id=ref, answer=row["hypothesis"])
    if len(predictions) != previous["arms"][arm]["answered"]:
        raise ValueError("Previous answers do not match their reported count")
    return predictions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--variant", choices=("s_cleaned", "oracle"), default="s_cleaned")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--context-chars", type=int, default=40000)
    parser.add_argument("--per-category", type=int, default=0, help="Use all cases when zero")
    parser.add_argument("--answer-model")
    parser.add_argument("--answer-arm", choices=("session_bm25", "passage_fusion", "turn_focus", "facets_fusion",
                                                 "facets_turn_focus"),
                        help="Generate answers only for this retrieval arm")
    parser.add_argument("--resume-hypotheses", type=Path,
                        help="Reuse completed answers from an earlier run with the same settings")
    parser.add_argument("--focus-turns", action="store_true", help="Also test per-turn ranking within selected sessions")
    parser.add_argument("--plan-model", help="Test query decomposition with this answer-endpoint model")
    parser.add_argument("--plan-file", type=Path, help="Save or reuse exact query plans")
    parser.add_argument("--answer-url", default="https://dashscope.aliyuncs.com/compatible-mode/v1")
    args = parser.parse_args()
    if args.top_k < 1 or args.context_chars < args.top_k or args.per_category < 0:
        parser.error("Select a positive result limit and enough space for each selected session")
    if args.answer_arm and (not args.answer_model
                            or args.answer_arm.endswith("turn_focus") and not args.focus_turns
                            or args.answer_arm.startswith("facets_") and not args.plan_model):
        parser.error("--answer-arm requires an answer model and the selected retrieval mode")
    if args.plan_file and not args.plan_model:
        parser.error("--plan-file requires --plan-model")
    if args.resume_hypotheses and (args.answer_arm is None or args.answer_arm.startswith("facets_")):
        parser.error("--resume-hypotheses requires one answer arm with deterministic retrieval")
    sources = TypeAdapter(list[BenchmarkSource]).validate_python(read_source_json(args.sources))
    source, = [s for s in sources if s.dataset == "longmemeval" and s.variant == args.variant]
    corpus = load_dataset(args.dataset, source)
    counts = {}
    cases = []
    for case in corpus.cases:
        label = "abstention" if case.is_abstention else case.category
        count = counts.get(label, 0)
        if not args.per_category or count < args.per_category:
            cases.append(case)
            counts[label] = count + 1
    print(f"LongMemEval {source.variant}: {len(cases)} questions", flush=True)
    plans, fallbacks = plan_queries(cases, args.plan_model, args.answer_url, args.plan_file) if args.plan_model else ({}, 0)
    outputs = [retrieve(case, args.top_k, args.context_chars, plans.get(case.case_id), focus=args.focus_turns)
               for case in cases]
    args.output.mkdir(parents=True, exist_ok=True)
    report = {"source_revision": source.revision, "source_sha256": source.sha256,
              "variant": source.variant, "case_count": len(cases), "top_k": args.top_k,
              "context_chars": args.context_chars, "arms": {}}
    if args.plan_model:
        report["search_planner"] = {"model": args.plan_model, "queries": sum(map(len, plans.values())),
                                    "fallbacks": fallbacks}
    failed = False
    for arm in outputs[0]:
        summary = {"retrieval": evidence_report(cases, outputs, arm),
                   "visible_turns": evidence_report(cases, outputs, arm, turns=True)}
        report["arms"][arm] = summary
        print(arm, summary["retrieval"].get("all"), flush=True)
        if args.answer_model and args.answer_arm in (None, arm):
            contexts = {case.case_id: item[arm]["contexts"] for case, item in zip(cases, outputs, strict=True)}
            previous = (resume_answers(args.resume_hypotheses, report, cases, arm, args.answer_model)
                        if args.resume_hypotheses else {})
            dated_cases = [replace(case, query=f"As of {case.query_source_date}, {case.query}")
                           for case in cases if case.case_id not in previous]
            fresh = answer_questions(args, dated_cases, contexts, max_tokens=320, retries=2) if dated_cases else []
            predictions = {ref: answer.answer for ref, answer in previous.items()}
            predictions.update((answer.case_id, answer.answer) for answer in fresh)
            scores = [score_answer_alternatives(predictions.get(case.case_id), case.answers)[0] for case in cases]
            summary.update(answer_model=args.answer_model, answered=len(predictions),
                           local_token_f1=sum(scores) / len(cases))
            failed |= len(predictions) != len(cases)
            with (args.output / f"{arm}-hypotheses.jsonl").open("x", encoding="utf-8") as output:
                for case in cases:
                    if case.case_id in predictions:
                        print(json.dumps({"question_id": case.case_id, "hypothesis": predictions[case.case_id]},
                                         ensure_ascii=False), file=output)
    write_json(args.output / "report.json", report)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
