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
