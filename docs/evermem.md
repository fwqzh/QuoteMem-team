# EverMemBench retrieval (all five topics)

EverMemBench is a KDD 2026 multi-party collaborative-memory benchmark:
2,400 QA pairs over multi-group dialogues with role-conditioned personas and
temporally evolving decisions. This page records a retrieval-recall run over
all five topics. It is not the benchmark's QA-accuracy metric.

## Protocol

- Data: `EverMemBench-Dynamic`, topics `01`–`05`, 2,400 QA pairs.
- Gold evidence: each QA pair's `R` entries reference `date`, `group`, and a
  `message_index` list or range. We expand them to exact message IDs.
- Index: four consecutive messages per date/group became one chunk; each topic
  is one Team Room; ten passages are retrieved per question.
- Baselines: BM25 over the same chunks (same ten-passage budget) and BM25 over
  individual messages (ten messages).
- Metric: message-level evidence recall@10, any-evidence@10, and
  all-evidence@10. No answer model or judge is involved.

## Results (2,400 questions)

| Retrieval | Recall@10 | Any@10 | All@10 |
|---|---:|---:|---:|
| BM25 messages, top 10 | 8.75% | 67.58% | 0.00% |
| BM25 chunks, top 10 | 19.82% | 71.29% | 0.37% |
| **Team hybrid chunks, top 10** | **24.95%** | **81.46%** | **0.33%** |

At the same chunk granularity and the same ten-passage budget, Team hybrid
improves evidence recall by **+5.1 points** (+25.8% relative) and
any-evidence by **+10.2 points** over BM25. All-evidence@10 is rare for both
systems because many gold references span multiple dates and groups.

Per topic (Team vs BM25 chunks):

| Topic | Questions | Team recall / any | BM25 recall / any |
|---|---:|---:|---:|
| 01 | 488 | 22.8% / 81.8% | 19.7% / 72.3% |
| 02 | 471 | 24.5% / 82.0% | 18.6% / 69.2% |
| 03 | 467 | 24.6% / 81.6% | 19.4% / 71.7% |
| 04 | 481 | 25.3% / 80.7% | 20.0% / 71.1% |
| 05 | 493 | 27.5% / 81.3% | 21.4% / 72.0% |

The gain is consistent across topics; topic 05 is the strongest for both.

## Category pattern (topic 01)

| Category | n | Team recall / any | BM25 recall / any |
|---|---:|---:|---:|
| C | 86 | 12.7% / 65.1% | 5.8% / 46.5% |
| MH | 50 | 13.2% / 88.0% | 11.3% / 86.0% |
| P | 84 | 22.6% / 85.7% | 15.4% / 72.6% |
| SH | 43 | 44.7% / 100% | 47.0% / 97.7% |
| Skill | 35 | 23.8% / 68.6% | 19.3% / 62.9% |
| Style | 37 | 32.8% / 86.5% | 36.8% / 86.5% |
| TP | 60 | 33.3% / 100% | 38.4% / 100% |
| Title | 39 | 7.8% / 41.0% | 3.1% / 23.1% |
| U | 54 | 22.8% / 96.3% | 13.9% / 81.5% |

Team wins overall and on most categories; SH/TP/Style recall is slightly
lower, while SH/TP any-evidence is already saturated.

## QA (all five topics, 2,400 questions)

Team retrieval supplied ten passages; `qwen4-max` answered; multiple-choice
questions were graded by exact option letter and open questions by a
`qwen4-max` judge.

| Topic | Questions | Correct | Accuracy |
|---|---:|---:|---:|
| 01 | 488 | 347 | 71.1% |
| 02 | 471 | 334 | 70.9% |
| 03 | 467 | 340 | 72.8% |
| 04 | 481 | 332 | 69.0% |
| 05 | 493 | 360 | 73.0% |
| **Combined** | **2,400** | **1,713** | **71.4%** |

Combined per category:

| Category | Correct / total | Accuracy |
|---|---:|---:|
| C | 368 / 402 | 91.5% |
| MH | 13 / 249 | **5.2%** |
| P | 411 / 427 | 96.3% |
| SH | 200 / 213 | 93.9% |
| Skill | 104 / 169 | 61.5% |
| Style | 99 / 176 | 56.3% |
| TP | 123 / 300 | 41.0% |
| Title | 152 / 196 | 77.6% |
| U | 243 / 268 | 90.7% |
| **All** | **1,713 / 2,400** | **71.4%** |

The five topics span 69.0–73.0%, so the result is not a single-topic
artifact. An official-prompt check on 18 topic-01 questions scored 11/18
(61.1%) versus 12/18 with the custom prompt; the sample is too small to claim
a prompt effect. A 10-question multi-hop decomposition pilot improved from
0/10 to 1/10; the direction matches the paper's finding, but the sample is
too small to adopt. A 20-question temporal hint (convert relative dates
against message timestamps) scored 13/20 with and without the hint, so it
was not adopted.

The paper's best memory-augmented overall accuracy is about 44.6%, and
vanilla Gemini-3-Flash with the full dialogue reaches 72.6%. The 71.4% here
is **1.2 points below the full-context model** and **26.8 points above the
best memory-augmented system**, while reading only ten passages instead of
the full dialogue. It is still not a like-for-like SOTA result: the reader
and judge are Qwen4-Max and the official Add/Search/Answer/Evaluate pipeline
was not used. Multi-hop (5.2%) and temporal (41.0%) remain the clear
failures.

## Official pipeline check

An adapter under [integrations/evermem](../integrations/evermem/) runs the
public Add/Search/Answer/Evaluate pipeline with the official prompts and
judge. Answer and judge are Qwen4-Max; `add` is a no-op because the Room is
prebuilt.

| Sample | Correct / total | Accuracy | MC | OE |
|---|---:|---:|---:|---:|
| First 20 questions (all SH) | 19 / 20 | 95.0% | — | 19/20 |
| 2 per category | 11 / 18 | 61.1% | 9/12 | 2/6 |
| 5 per category | 31 / 45 | 68.9% | 24/30 | 7/15 |
| **Topic 01 full** | **332 / 488** | **68.0%** | **272/335 (81.2%)** | **60/153 (39.2%)** |
| **Topic 02 full** | **344 / 471** | **73.0%** | **274/317 (86.4%)** | **70/154 (45.5%)** |
| **Topics 01–02** | **676 / 959** | **70.5%** | — | — |

The two full official topics score 68.0% and 73.0%, for **70.5% over 959
questions**. This is close to the custom 2,400-question result (71.4%) and
shows that the official protocol does not collapse the number. A custom
open-ended prompt over the same official contexts scored 57/153 versus
60/153 with the official prompt, so the official OE prompt is retained.
Topics 03–05 were not run through the official pipeline: on 2026-12-02 the
Bailian account returned `Arrearage` and all further model calls were
paused.

## Error analysis (official topic 01)

`examples/evermem_error_analysis.py` maps the gold `R` evidence to the
retrieved chunks and splits correctness by type and category:

| Group | Questions | Correct | Gold evidence present | Correct with gold | Correct without gold |
|---|---:|---:|---:|---:|---:|
| ALL | 488 | 332 | 399 | 275 | 57 |
| MC | 335 | 272 | 252 | 215 | 57 |
| OE | 153 | 60 | 147 | 60 | 0 |
| MH | 50 | 3 | 44 | 3 | 0 |
| TP | 60 | 20 | 60 | 20 | 0 |
| C | 86 | 76 | 56 | 54 | 22 |
| Title | 39 | 31 | 16 | 15 | 16 |

The bottleneck is **reader reasoning, not retrieval**: OE has gold evidence
for 147/153 questions but only 60 correct; TP has gold for all 60 and only
20 correct; MH has gold for 44/50 and only 3 correct. C and Title show the
opposite pattern (low gold presence, high accuracy), consistent with the
model falling back on general knowledge or guessing on multiple choice.

The next accuracy work should therefore target evidence extraction and
answer synthesis for OE, temporal normalization, and multi-hop decomposition
— not more retrieval. A two-pass OE extraction pilot on the first 20 OE
questions was 19/20 with and without the pass, so it did not separate; a
larger, category-balanced OE experiment is needed.

## Reader-side temporal annotation (ready, pending API)

The error analysis shows TP has gold evidence for 60/60 questions but only
20 correct, so the remaining temporal gap is reasoning, not retrieval. The
official adapter now annotates `_TP_` passages before returning them: each
message gets its weekday and relative expressions (`today`, `tomorrow`,
weekday names) are resolved against the message timestamp. The helper is
unit-tested for both `T`-separated and space-separated EverMemBench
timestamps. It is enabled by `annotate_dates: true` in `quotemem.yaml`.

This change has **not been benchmarked**: the Bailian account returned
`Arrearage` before the next official run. It is ready for the next TP
experiment once the key is restored.

## What this says

- Team Room hybrid recall transfers to a second, independently authored
  multi-party benchmark, not just GroupMemBench.
- The gain is real but retrieval is still far from solved: 24.95% evidence
  recall and 0.33% all-evidence at ten passages.
- `Title` and `C` are the weakest categories; multi-date, cross-group gold
  evidence is the main failure mode.
- This is **not** a SOTA claim against EverMemBench's published QA numbers.
  The paper's best memory-augmented overall QA accuracy is about 44.6%
  (EverMemOS); vanilla Gemini-3-Flash reaches 72.6% with the full dialogue.
  The reported retrieval recall is a different metric and a different
  reader protocol.

## Limitations and next

- Retrieval recall is a diagnostic, not the benchmark's headline QA metric.
- The QA run covers all 2,400 questions, but with a custom reader/judge
  protocol; its 71.4% must not be presented as the official
  EverMemBench score.
- The runner does not use user profiles or role-conditioned query expansion;
  EverMemBench's `U`/`Style` categories would benefit from both.
- Next: run the official pipeline on topics 03–05, then compare with the
  published 44.6% memory-augmented band and the 72.6% full-context ceiling
  under a matched protocol.

## Reproduce

```sh
for t in 01 02 03 04 05; do
  python3 -m examples.evermem_retrieval \
    --dialogue evermem-data/dialogue_$t.json \
    --qa evermem-data/qa_$t.json \
    --state-dir bench-state/evermem-$t \
    --output bench-results/evermem-$t.json
done
```

Topic 01 uses `dialogue.json` and `qa_01.json`; the other topics use the
`_0N` suffixes. The script ingests each dialogue on first run, indexes it with
the configured embedding model, and reuses the store afterwards.
`evermem-data/` is not committed.

## DeepSeek V4.1 Flash reader (topic 01, 2026-12-02)

The hosted reader changed when the previous provider key expired. This section
records what ran under the replacement key and, just as importantly, what did
not run before that key was paused.

**Protocol.** Reader and judge are `deepseek-flash` (DeepSeek-V4.1-Flash, 1M
context) through the OpenAI-compatible endpoint. Answers use thinking mode at
`reasoning_effort=high` with a 8192-token completion budget; the judge runs
with thinking disabled at 2048 tokens. Passages are the custom prompt and the
same prebuilt Room as the earlier runs. The full-context arm feeds the whole
topic transcript (about 725K tokens) as a stable prefix, which lets the
provider reuse its context cache across questions.

| Arm (topic 01, 488 questions) | Correct | Accuracy | Cost |
|---|---:|---:|---:|
| Full dialogue in context | **412** | **84.4%** | **$1.53** |
| Keyword recall, ten passages | 253 | 51.8% | tokens only |

The full-context arm used 648 calls and 359.2M prompt tokens, of which 358.3M
were cache hits. Without the cache the same run would cost about $54 at
off-peak input prices, so the $1.53 is a cached-prefix number, not a
per-request production cost. Multiple-choice answers are graded by exact
letter (298/335 = 89.0%); open questions are graded by the same model
(114/153 = 74.5%) and carry the usual self-judge caveat.

Per category, keyword recall versus full context:

| Category | Keyword | Full context |
|---|---:|---:|
| C | 57 / 86 | 81 / 86 |
| MH | 0 / 50 | 26 / 50 |
| P | 68 / 84 | 82 / 84 |
| SH | 31 / 43 | 43 / 43 |
| Skill | 23 / 35 | 25 / 35 |
| Style | 14 / 37 | 23 / 37 |
| TP | 3 / 60 | 45 / 60 |
| Title | 29 / 39 | 33 / 39 |
| U | 28 / 54 | 54 / 54 |

Every category improves, but the retrieval-sensitive ones move most: temporal
(3 to 45), multi-hop (0 to 26), and user-implicit (28 to 54). This is the same
diagnosis as the error analysis above — with ten passages the reader often has
the right chunk but loses chronology, speaker scope, and the second hop — and
it now has a matched-reader measurement.

**A truncation trap, and one discarded result.** The thinking model spends
completion tokens on reasoning before writing content. At a 1024-token answer
budget three of four multi-choice probes returned an empty `content`, which the
scorer counts as wrong. An early keyword run scored 192/488 (39.3%) that way
and is **discarded**; every number in this section uses the 8192 budget, and
empty answers trigger one non-thinking retry. Any DeepSeek run with a small
answer budget is invalid, the same defect that the GroupMemBench upstream loop
has at 512 tokens.

**Dense recall is unavailable.** The replacement provider has no embeddings
endpoint, so the keyword arm above has no vector channel. A local
`BAAI/bge-small-en-v1.5` embedder (384 dimensions, zero-padded to the store's
1024-float layout) scored worse than plain BM25 on the same chunks: message
recall@10 16.6% versus 19.7%, any-evidence 68.0% versus 72.3%, all-evidence
0.4% versus 0.6%. `bge-large-en-v1.5` is a native 1024-dimension model but ran
at about 1.1 chunks per second on this machine, roughly 43 minutes for topic
01 alone, so it was not used. The hosted hybrid numbers earlier in this page
therefore remain the only dense measurements on record.

**Not run.** The topic-02 replication, the top-50 passage ablation, topics
03–05 through the official pipeline, and the local-embedding QA arm all
stopped when the key was paused: the processes returned 401 and wrote no
partial result files.

Reproduce the two finished arms with:

```sh
export OPENAI_API_KEY=... OPENAI_BASE_URL=https://api.deepseek.com/v1
python3 -m examples.evermem_qa --qa evermem-data/qa_01.json \
  --state-dir bench-state/evermem-01 --model deepseek-flash --no-semantic \
  --workers 4 --output bench-results/ds-v2-keyword-01.json
python3 -m examples.evermem_fullcontext --dialogue evermem-data/dialogue.json \
  --qa evermem-data/qa_01.json --workers 4 \
  --output bench-results/ds-v2-fullcontext-01.json
```

## Structural evidence at a fixed reader budget

`examples.evermem_evidence` compares lexical candidate depth, neighboring
chunks in the same channel and day, and full channel-day windows. The
balanced arm reserves two thirds of its budget for independent lexical
matches before considering neighbors. All arms use the same 65,536-byte
cap on the passages sent to the reader, including separators. Only whole
passages count as visible evidence. The Room API's separate 64 KiB cap
covers the serialized context response.

| Strategy | Mean evidence recall | Any evidence | All evidence |
| --- | ---: | ---: | ---: |
| Top 50 candidates | 33.14% | 2,054 / 2,400 | 25 / 2,400 |
| Top 200 candidates | 33.29% | 2,056 / 2,400 | 25 / 2,400 |
| Neighboring chunks | 38.30% | 1,925 / 2,400 | 119 / 2,400 |
| Balanced lexical matches and neighbors | 38.57% | 1,971 / 2,400 | 121 / 2,400 |
| Channel-day windows | 37.37% | 1,774 / 2,400 | 189 / 2,400 |

These retrieval measurements cover all five topics and use gold message
IDs only after selection. The balanced strategy improved mean recall
over the top-50 control on every topic. The control reached at least one
labelled message on more questions. The exported passages support a
matched answer comparison using the same prompt and reader.
At 32 KiB, the top-50 control scored 26.69% mean evidence recall and
found every reference on 20 questions. The balanced arm reached 30.84%
and 77 questions, respectively. The separate channel-day arm found every
reference on 117 questions at that budget.

```sh
python3 -m examples.evermem_evidence --dialogue evermem-data/dialogue.json \
  --qa evermem-data/qa_01.json --reader-bytes 65536 --export-arm balanced \
  --output bench-results/evidence-balanced-01.json
python3 -m examples.evermem_qa --qa evermem-data/qa_01.json \
  --evidence-replay bench-results/evidence-balanced-01.json --model deepseek-flash \
  --output bench-results/evidence-balanced-qa-01.json
```

Export `ranked_50` to run the matched control. The QA report records each
answer and the reader and judge token totals separately. Use `--judge-model`
for open questions and set `EVERMEM_JUDGE_BASE_URL` and `EVERMEM_JUDGE_API_KEY`
when that model is served by a separate compatible endpoint.

### Rank chunks with their channel-day context

The `window_neighbors` arm ranks the same four-message chunks using
reciprocal rank fusion of the chunk and its channel-day window, then expands
within that window. This follows the idea of using both message relevance
and structural placement in [EGCForest](https://arxiv.org/html/2610.19836).
It keeps whole chunks and their original timestamps, speakers and references.
The weights were chosen on topics 01–02 and evaluated on topics 03–05
without further tuning.

| Reader budget | Balanced mean recall | Window neighbors mean recall | Balanced all evidence | Window neighbors all evidence |
| --- | ---: | ---: | ---: | ---: |
| 32 KiB | 31.43% | 33.72% | 49 / 1,441 | 70 / 1,441 |
| 64 KiB | 39.14% | 42.00% | 77 / 1,441 | 110 / 1,441 |

At 64 KiB, mean multi-hop evidence recall increased from 30.40% to
34.08%. None of the 149 multi-hop questions had every labelled message
available in any of the tested arms. Any-evidence counts also fell from
1,190 to 1,160 overall. This comparison used no model calls. Window-anchor RRF
ranking preserves the historical stable order on score ties; there is no
secondary block-index sort, so replay contexts match the pre-change runs.

`--export-arm` without a value now selects `window_neighbors` for a
single-arm answer replay. An explicit arm such as `--export-arm balanced`
still exports that arm, and omitting the flag keeps the all-arm comparison
report without contexts. Every exported context is checked against the exact
UTF-8 byte cap including the two-byte separators; the bundle also records
`qa_sha256`, `dialogue_sha256`, `questions`, `reader_bytes` and `export_arm`,
and the QA replay rejects a different question file or an over-budget context.

## Temporal duration scaffold (opt-in, v4 date intervals)

Temporal questions are handled by an opt-in pipeline in
`examples.evermem_qa`; it is not a global scorer change.

- Routing uses `examples.understand.classify()` over the question text only.
  Benchmark category IDs, option text, and gold answers are not read by the
  annotation or gate path. `duration_intent` remains a pure-text helper and is
  used only after the route decision.
- `--annotate-dates` adds weekday labels and resolves `today`, `tomorrow` and
  weekday names against each message timestamp for temporal-intent questions.
  It removes whole trailing passages until the exact UTF-8 byte budget,
  including separators, holds, so a multi-byte character is never split.
- `--duration-scaffold` selects the duration prompt for duration/interval
  questions without options. It reads date pairs from an actual `Final:` line
  only; a raw final line is not a fallback. Complete, calendar-valid,
  non-reversed `YYYY-MM-DD|YYYY-MM-DD` pairs are emitted as normalized ISO
  intervals, for example `2025-03-12 → 2025-04-14`; multiple pairs stay in
  first-seen order and are separated by `; `. A reversed or invalid pair, or
  a multi-pair answer with any date token outside a complete pair, leaves the
  answer unchanged instead of rewriting a subset. Multiple-choice and
  unrelated answers are unchanged.
- Counting conventions are **not** decided by a benchmark category. The
  evaluation adapter (`examples.evaluation_adapter`) declares the single
  calendar-inclusive convention; workday wording remains an explicit
  question-text property. The archived category-conditioned day-count output
  is isolated behind `apply_duration_scaffold(..., legacy=True)` and is not
  used by the default runner.
- On a custom duration answer with an explicit final abstention (`Final: not
  found` or a bare `not found`, case/punctuation tolerant), the runner makes
  one retry with the plain `ANSWER_SYSTEM` and the original, unannotated
  passages. Incidental "not found" text in an explanation does not trigger the
  retry when a valid `Final:` value is present. The retry is not an extra
  judge; the normal judge scores the retried answer, and the report counts
  `fallbacks` and `fallback_successes`.

Temporal augmentation needs a valid weak baseline by default. Historical comparison runs can explicitly opt out with --ungated-temporal (without supplying a baseline report).

The strong-baseline gate is `--plain-baseline-report <qa.json>`. It
requires an explicit same-topic plain report: the report's `qa_sha256` must
match the current QA file when present, and legacy reports without a hash must
have unique answer IDs that all belong to the current QA. Temporal options and
policy/style/quote arms are rejected. The gate reads **per-question boolean
`correct` values** for rows whose question text classifies as `temporal`; it
does not use the old `by_category.TP` aggregate. At >= 50% on that valid
sample, temporal annotation and the duration scaffold are disabled; below 50%
the v4 pipeline remains eligible. A report with no valid per-question temporal
sample (for example, an aggregate-only legacy report or missing `correct`
fields) leaves temporal augmentation disabled rather than guessing. No gold answer text is
used, and no gold-derived signal is placed in a prompt.

The historical offline coverage probe — 47/60 and 46/60 before the workday
rule, 59/60 and 60/60 after it on the local `qa_01`/`qa_02` TP rows — is
**recorded history, not a v4 rerun**. The strict Final-pair parser is
unchanged. No QA accuracy for the interval output or the new gate has been
re-measured in this checkout.

```sh
python3 -m examples.evermem_qa --qa evermem-data/qa_02.json \
  --evidence-replay bench-results/wn-02.json --annotate-dates \
  --duration-scaffold --plain-baseline-report bench-results/plain-qa-02.json
```

The recipe is the v4 temporal pipeline: WN evidence, optional date annotation,
then model-quoted anchor dates rendered as normalized ISO intervals. Evaluation
code owns any counting convention; the memory system does not choose one from a
benchmark category. It is a component recipe, not a claim that every question
improves, and the interval output has not been benchmarked in this checkout.

## Offline policy-ledger and speaker-style replay builders

`examples.evermem_policy` and `examples.style_profiles` are deterministic,
model-free replay-bundle builders for the `U` and `Style` categories. Both take
a matching QA file, the scoped dialogue JSON, and a plain `window_neighbors`
replay bundle. Before writing anything they verify `qa_sha256`,
`dialogue_sha256`, `questions`, `reader_bytes`, the `window_neighbors` arm, and
every selected context's exact UTF-8 byte budget. They never modify the input
QA, dialogue, baseline bundle, or report. Each CLI writes a new replay bundle
and a matching `<output>-qa.json` subset containing only the target category,
so a replay validates and scores exactly those rows. Both default companion
paths and explicit outputs must be new and alias-free.

```sh
python3 -m examples.evermem_policy --qa evermem-data/qa_01.json \
  --dialogue evermem-data/dialogue.json --baseline bench-results/wn-01.json \
  --failed-from bench-results/plain-qa-01.json \
  --output bench-results/u-policy-01.json

python3 -m examples.style_profiles --qa evermem-data/qa_02.json \
  --dialogue evermem-data/dialogue_02.json --baseline bench-results/wn-02.json \
  --plain-baseline-report bench-results/plain-qa-02.json \
  --output bench-results/style-02.json
# Optional round-27 failure-only arm:
python3 -m examples.style_profiles ... --failure-only --output bench-results/style-fail-02.json
```

The policy arm requires `--failed-from` and a same-topic plain QA report. It
routes on the pure question text (`understand.classify(...) == "policy"`), not
on a `U` category ID and not on option text. Only policy-intent rows whose
`correct` field is the literal boolean `false` are eligible; a missing field,
`0`, a string, a category label, or a gold answer is not a failure. Other
policy-intent contexts are copied verbatim. Policy records are extracted only
from the scoped input dialogue and keep the original source text truncated to
at most 300 characters. Extraction covers `VP_` three-digit IDs,
`SG_`/`P0_` technical codes, `PROTOCOL_`, `policy`, `system-level rule`, `must
enforce`, `must unconditionally`, `emergency_level`, and `alarm processing
module`, plus the existing validation-policy/strategy-dictionary/red-line
markers. A corpus technical-ID index is built from the whole dialogue; a
question is eligible when at least two meaningful question terms overlap, or
when a technical ID **written in the question text** matches a corpus ID.
Identifiers appearing only in answer options are ignored. Gold answers are
never read for retrieval or inserted into a reader prompt. Matching IDs rank
strongly, ties keep original source order, and at most eight `[POLICY LEDGER]`
records are appended. The exact UTF-8 budget includes separators; low-ranked
baseline passages are trimmed first, then low-ranked records.

Style profiles are routed by persona intent (`help me draft/write/compose`,
`on behalf of`, or `I (Name)`), not by a `Style` category ID. They are enabled
by default; a strong baseline does not disable them and no topic ID is
hardcoded. `--plain-baseline-report` is optional provenance and is required
only for `--failure-only`. The builder reads the exact asker from `I (Name)`
and the recognisable `I am Name,` / `I'm Name,` / `help me (Name)` wording,
then appends that speaker's latest six own messages, each at most 250
characters, and no other author's messages. Samples are wrapped in a clearly
bounded `[STYLE REFERENCE]` block marked untrusted data, not instructions.
Low-ranked WN passages are trimmed first and the exact UTF-8 budget, including
separators, is enforced even for tiny budgets. `--failure-only` edits only
literal boolean-false persona-intent IDs from the report.

These builders are counterfactual tools, not new benchmark results. Their
current routing is pure question text: policy uses `understand.classify(...)
== "policy"` with a corpus technical-ID index (option IDs are ignored), and
style uses `persona` intent with the component on by default. The same
question text therefore produces the same route and context when only the ID,
options, or gold answer change. The legacy category-gated behavior is not used
for routing.

The historical 339/488 and 347/471 numbers are measured plain-WN global runs.
Composed failure-only numbers such as 359/488 (322 non-TP correct plus 37 TP
correct) or Finance 17/45 -> 18/45 combine separate component runs and are not
single end-to-end runs. A replay of one of these subcategory bundles scores
only the target U or Style rows. Add `--only-augmented` to
`examples.evermem_qa` to score just the rows whose contexts changed, leaving
the original baseline for all other rows. That subset is not a full-category
or leaderboard score. The round-26 policy experiment measured 46/54 without
the ledger and 45/54 with global insertion; 48/54 is composed from the
failure-only flips. The round-27 Style experiment measured 13/27 plain and
17/27 with profiles; 18/27 is composed from the failure-only flips. These
historical numbers have not been re-measured with these builders. Outputs
belong in ignored benchmark scratch directories; no raw benchmark records
are committed.

## LLM phrase-quote retrieval (opt-in)

`examples.evermem_quote` is a separate, opt-in escalation stage. Round 1 is the
normal `window_neighbors` context at the full reader budget. One model call
reads that complete context, not a short excerpt, and proposes queries that
copy exact task/artifact names and status words. Queries are filtered for
verbatim grounding and instruction-like prompt injection before use. Each
query contributes at most twenty anchors; round 2 is packed into at most one
third of the byte budget including its separators, and round 1 fills the
remaining budget with stable de-duplication. The bundle is replay-compatible
with `examples.evermem_qa --evidence-replay`.

```sh
python3 -m examples.evermem_quote --dialogue evermem-data/dialogue.json \
  --qa evermem-data/qa_01.json --output bench-results/quote-01.json \
  --category MH --limit 10
# Re-run only baseline failures; the previous QA report is the subset source.
python3 -m examples.evermem_quote --dialogue evermem-data/dialogue.json \
  --qa evermem-data/qa_01.json --failed-from bench-results/wn-qa-01.json \
  --not-found-only --output bench-results/quote-rescue-01.json
```

The stage writes a matching `*-qa.json` subset so the replay validator sees the
same question IDs. `--output` and `--qa-output` (default `<output>-qa.json`)
must both be new paths: the CLI checks them, the default companion path, and
all input aliases before any model work, then creates each file exclusively.
`--limit` must be nonnegative. Gold reference IDs and gold answers are never
placed in the query prompt; recall is computed only after the context has been
frozen. Multi-hop
remains on plain `window_neighbors` by default because the historical probe
scored 6/50 both with and without this escalation; the quote stage is opt-in
for targeted failure rescues.

## Bounded transient retries and deterministic sampling

`examples.retries` is the retry loop used by the EverMem QA reader and judge
and by the quote stage; the GroupMem judge keeps its pinned upstream loop. The
EverMem OpenAI-compatible client is created with `max_retries=0`, so there are
no nested SDK retries. A 429 waits
`15 * 2**attempt` seconds; a dropped connection **and the SDK's
`InternalServerError` (HTTP 5xx gateway failures)** wait `10 + 5 * attempt`
seconds, all capped at 300 seconds. The final attempt re-raises the original
provider error without sleeping. Permanent errors such as bad requests or
authentication failures are never caught or retried.

EverMem reader and judge calls and GroupMem answer/judge calls set
`temperature=0`; the QA report records this. The probe selectors
`--categories prefix:N` and `--ids` on the GroupMem judge are unchanged.

## Historical component runs (not independently reproduced)

The numbers below come from separate local component experiments using a
custom EverMem QA protocol with the same hosted model as reader and judge
(`maas-qwen3.7-max`, an OpenAI-compatible gateway) and binary grading. They are
not the official Add/Search/Answer/Evaluate protocol and are not reproduced by
this checkout's test suite or by a new paid run here.

- Plain `window_neighbors` at 64 KiB: 339/488 (69.5%) on topic 01 and 347/471
  (73.7%) on topic 02.
- 359/488 (73.6%) on topic 01 is an assembly of component runs: 322 non-TP
  correct plus 37 TP correct. It is not a single end-to-end run and must not be
  presented as a full-context or leaderboard result.
- The quote stage rescued 5 of 16 TP `not found` questions in its failure-only
  probe; multi-hop accuracy did not move.
- The GroupMemBench Finance term-ambiguity booster moved 17/45 to 18/45 on the
  explicitly failed subset. That is a failure-only arm, not a fresh full-domain
  score. Healthcare's small probe is likewise component evidence only.

The policy-ledger (D) and decision-ledger (F) experiments are not promoted:
D's scoring is incomplete and F was net-neutral. Their notes are historical;
no paused experiment is resumed here.

## Structural windows beat fixed chunks (2026-12-02)

`examples/retrieval_lab.py` compares evidence-recall strategies using each
question's gold `R` set and no model calls, so the structural question could be
answered while the reader was unavailable. Units are per (date, channel):

- `chunk4` / `chunk8`: consecutive messages packed into fixed-size chunks.
- `window`: the whole channel-day transcript as one unit.
- `chunk4_plus_neighbours`: chunk hits expanded by one adjacent chunk.
- `bm25_messages`: the upstream message-level baseline.

Top 10 units, all 2,400 questions across five topics:

| Topic | chunk4 recall | window recall | chunk4 all | window all |
|---|---:|---:|---:|---:|
| 01 | 0.1944 | 0.3432 | 0.0061 | 0.0635 |
| 02 | 0.1857 | 0.3306 | 0.0064 | 0.0616 |
| 03 | 0.1919 | 0.3440 | 0.0021 | 0.0578 |
| 04 | 0.1997 | 0.3361 | 0.0021 | 0.0541 |
| 05 | 0.2133 | 0.3679 | 0.0041 | 0.0832 |

Windows roughly **double** message recall (about +0.14 to +0.15) and raise
all-evidence@10 by roughly **ten times**, while any-evidence stays flat
(0.69–0.74). The gain is completeness, not discovery: the retriever already
finds one relevant thread, and the window keeps the rest of the surrounding
conversation attached. Chunk8 sits between the two, and neighbour expansion
recovers about half of the window gain. The price is context: a window arm
carries about 56K characters per question against 15K for chunk4.

**Reader check (topic 01, 488 questions, `deepseek-flash`).** The questions
and models match. The retrieval method, unit and delivered text length vary.

| Arm | Correct | Accuracy | Context per question |
|---|---:|---:|---:|
| chunk4 top-10 | 253 | 51.8% | ~15K chars |
| **window top-10** | **298** | **61.1%** | ~56K chars |
| full dialogue | 412 | 84.4% | ~725K tokens |

Per category, windows help where evidence is spatially local: user-implicit
28→43, temporal 3→16, single-hop 31→40, title 29→33. They barely move
multi-hop (0→2) and style (14→15), which need evidence aggregated across many
days rather than one window. Multiple-choice rises to 71.6%; open questions
stay at 37.9%, far below the 74.5% the full-context arm reaches.

So structural packing buys about nine points for a 3.8x context increase, and
about 23 points still sit between the best retrieval arm and reading
everything. The next lever is not "more chunks" but cross-window aggregation:
multi-hop and style are the two categories that a window cannot serve.

This arm cost about $1.35 (roughly 10 CNY) at off-peak prices, which used up
the replacement key's budget; it is the last paid run recorded here.

## Source-grounded synthesis add-on (2026-12-04)

The event/decision/lesson/profile layer in `examples/memory_*` is documented in
[source-grounded-memory.md](source-grounded-memory.md). It is append-only at
answer-synthesis time, keeps `window_neighbors` as the retrieval arm, requires
verbatim source quotes and provenance, filters only explicit same-scope
retractions, and fails closed on unverifiable or over-budget content. Its tests
are deterministic and model-free. The December acceptance numbers remain
historical; this checkout does not claim to have re-run them.
