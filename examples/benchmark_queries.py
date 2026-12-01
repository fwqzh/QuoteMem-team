"""Decompose benchmark questions before retrieval, using only the question text."""

import json
import os
from concurrent.futures import ThreadPoolExecutor

from quotemem_team.store import digest


SYSTEM = (
    "Write up to three short, complementary search queries for retrieving evidence to answer the question. "
    "When the question has separate clues or events, target each independently. Keep provided entities, roles, "
    "dates, and constraints where relevant. Do not speculate about the answer or invent identifiers. "
    "A simple question only needs a rewrite when it adds a useful search angle. "
    'Return only a JSON object with a "queries" array of strings. An empty array is valid.'
)


def plan_queries(cases, model, endpoint, path=None):
    from openai import APIConnectionError, APIStatusError, OpenAI

    expected = {"model": model, "input_digest": digest([SYSTEM, endpoint, [(c.case_id, c.query) for c in cases]])}
    if path is not None and path.exists():
        cached = json.loads(path.read_text(encoding="utf-8"))
        if cached["settings"] != expected or set(cached["queries"]) != {case.case_id for case in cases}:
            raise ValueError("Search plan file belongs to a different question set or planner")
        plans = cached["queries"]
        fallbacks = cached["fallbacks"]
        if (type(fallbacks) is not int or not 0 <= fallbacks <= len(cases)
                or any(decode_plan(json.dumps({"queries": plans[c.case_id]}), c.query) != plans[c.case_id]
                       or plans[c.case_id] is None for c in cases)):
            raise ValueError("Search plan file contains invalid queries or fallback counts")
        return plans, fallbacks
    key = os.environ.get("AML_ANSWER_API_KEY")
    if not key:
        raise ValueError("Set AML_ANSWER_API_KEY to use query decomposition")
    with OpenAI(api_key=key, base_url=endpoint, max_retries=2, timeout=30) as client:
        def plan(case):
            try:
                response = client.chat.completions.create(
                    model=model, temperature=0, max_tokens=240,
                    messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": case.query}],
                )
            except APIConnectionError:
                return None
            except APIStatusError as error:
                if error.status_code in (408, 409, 429) or error.status_code >= 500:
                    return None
                raise
            return decode_plan(response.choices[0].message.content or "", case.query) if response.choices else None

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = dict(zip((case.case_id for case in cases), pool.map(plan, cases), strict=True))
    plans = {case: queries or [] for case, queries in results.items()}
    fallbacks = sum(q is None for q in results.values())
    if path is not None:
        with path.open("x", encoding="utf-8") as output:
            json.dump({"settings": expected, "queries": plans, "fallbacks": fallbacks}, output, ensure_ascii=False)
            output.write("\n")
    return plans, fallbacks


def decode_plan(raw, question):
    raw = raw.strip()
    if raw.startswith("```") and raw.endswith("```"):
        raw = raw.partition("\n")[2].removesuffix("```").strip()
    try:
        queries = json.loads(raw)["queries"]
    except (ValueError, TypeError, KeyError):
        return None
    if not isinstance(queries, list) or any(not isinstance(q, str) for q in queries):
        return None
    seen = {" ".join(question.split()).casefold()}
    distinct = []
    for query in queries:
        query = " ".join(query.split())
        normalized = query.casefold()
        if query and len(query) <= 240 and normalized not in seen:
            distinct.append(query)
            seen.add(normalized)
        if len(distinct) == 3:
            break
    return distinct


def merge_ranked(original, supplemental, *, limit, reserve):
    # Keep the strongest original candidates, then take one from each separate clue in turn.
    seen = set(original[:reserve])
    result = list(dict.fromkeys(original[:reserve]))
    streams = [iter(items) for items in supplemental]
    while streams and len(result) < limit:
        remaining = []
        for values in streams:
            value = next((candidate for candidate in values if candidate not in seen), None)
            if value is not None:
                seen.add(value)
                result.append(value)
                remaining.append(values)
            if len(result) == limit:
                break
        streams = remaining
    result.extend(dict.fromkeys(value for value in original[reserve:] if value not in seen))
    return result[:limit]
