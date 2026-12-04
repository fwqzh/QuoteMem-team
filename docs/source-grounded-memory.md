# Source-grounded records for answer synthesis

This page documents the 2026-12-04 add-on layer in `examples/memory_*` and
`examples/understand.py`. It is an **answer-synthesis provenance layer**, not a
retrieval arm. The existing `window_neighbors` evidence and its byte-budget
behavior are unchanged.

No benchmark model call was made for this implementation. The numbers in the
December plan remain historical component results; they are not re-measured
here and are not presented as a fresh end-to-end score.

## Modules

| Module | Responsibility |
|---|---|
| `examples/understand.py` | Pure-question-text intent classification and asker/entity extraction. Never reads IDs, options, gold, or reference evidence. |
| `examples/memory_store.py` | `MemoryRecord` (frozen, source/provenance required, verbatim quote <= 300 chars) and a deterministic indexed `MemoryStore`. |
| `examples/memory_ingest.py` | Corpus-only extraction of event / decision / lesson / profile records, exact quote windows, optional injected verifier, explicit supersession links. |
| `examples/memory_router.py` | Intent plan, source-grounding check, explicit same-scope supersession filter, stable ranking, optional >=2-support gate. |
| `examples/memory_synthesize.py` | Append-only UTF-8-bounded composition, provenance summary, final byte accounting. |
| `examples/evaluation_adapter.py` | One declared evaluation convention for date-interval conversion; legacy conventions are isolated. |

`examples/memory_layer.py` and `examples/memory/` are convenience re-exports.

## Data contract

`MemoryRecord` requires:

- `kind` in `event`, `decision`, `lesson`, `profile`;
- a non-empty `text` quote of at most 300 characters;
- a non-empty `source` channel and `speaker`;
- a valid `datetime` or ISO-8601 `timestamp`.

There is no constructor path for an unsourced record. Ingestion emits only
contiguous source substrings. A record whose quote is not verbatim in the
source message is dropped before any optional verifier runs.

The extraction boundaries use a preferred source excerpt of 199 characters and
a hard quote cap of 300 characters. Long messages keep a contiguous window
around the marker; the window is never cut inside a UTF-8 code point.

## Ingestion

```python
from examples.memory_ingest import ingest_dialogue, source_index

result = ingest_dialogue(dialogue_json)
print(result.stats)          # total, by_kind, extracted, kept, rejected
for record in result.store.records():
    print(record.render())
```

Extraction covers:

- `event`: explicit start/completion wording with an optional named artifact;
- `decision`: policy/rule/decision markers with a commitment level
  (`committed`, `proposal`, `tentative`);
- `lesson`: retrospective markers such as `taught us`, `we learned`,
  `lesson from`, `from experience`;
- `profile`: each speaker's latest six own messages, emitted as verbatim
  samples with `member` and `aspect`.

An optional verifier is dependency-injected. It is called in batches of 15
and must return a boolean list, accepted indices, or accepted record IDs.
Malformed output rejects the whole batch (fail closed). No real model is
required by the layer or its tests.

```python
def fake_verifier(batch):
    return [record.kind != "lesson" for record in batch]

result = ingest_dialogue(dialogue, verifier=fake_verifier)
```

## Routing and supersession

`examples.memory_router.PLAN` maps:

| Intent | Record kinds |
|---|---|
| `temporal` | event, decision |
| `policy` | decision |
| `experience` | lesson, decision |
| `persona` | profile |
| `lookup` | none |

The intent is computed from question text only. Ranking is deterministic:
entity hits, asker/speaker match, commitment level, then recency and record
sort key.

A later decision removes an earlier same-scope decision only when all of the
following hold:

1. the later record is committed and strictly later;
2. its text contains explicit replacement/revocation wording;
3. its scope or artifact matches the earlier record in the same source.

Speculative `maybe` / proposal language is not linked and does not remove
anything. This is intentionally narrower than treating every mention of
"replace" as a confirmed supersession.

An optional `verification_gate(records, min_support=2)` keeps event/decision/
lesson families with at least two corroborating records; profile samples are
exempt. It is opt-in for the minimal layer.

## Synthesis

Records are appended **after** the window-neighbors passages in a clearly
delimited block. The block is untrusted quoted data, never instructions.

```python
from examples.memory_synthesize import compose_context

result = compose_context(
    wn_passages, store, question, budget_bytes,
    source_lookup=source_index(dialogue_json),
)
print(result.passages)
print(result.provenance)  # kind/timestamp/source/speaker/80-char excerpt
```

Budget rules:

- bytes are counted as `"\n\n".join(passages).encode("utf-8")`;
- low-ranked window passages are trimmed from the tail first, so the record
  block can fit;
- if even one record cannot fit, the original window context is returned
  instead of replacing it with memory;
- whole records and whole passages are removed; UTF-8 is never split.

`append_records` performs no retrieval and does not widen any permission. It
only composes text that the caller already retrieved and the citations permit.

Use --source-dialogue <dialogue.json> with --evidence-replay to opt in
through the offline evaluation runner. The dialogue must match the original
replay hash. This does not change production room retrieval or visibility rules.

## Tests

Deterministic, model-free coverage lives in `tests/test_memory_layer.py` plus
the updated `tests/test_benchmark_improvements.py`:

```sh
python -m pytest -q \
  tests/test_benchmark_improvements.py tests/test_memory_layer.py
```

The tests cover pure-text invariance under changed IDs/options/gold, exact
quote boundaries, missing-source rejection, injected verifier batches,
explicit/tentative supersession, stable selection, non-verbatim fail-closed
behavior, and exact UTF-8 budgets.
