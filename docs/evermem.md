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

## QA pilot (topic 01, 135 questions)

A stratified pilot asked five to fifteen questions per category from topic 01.
Team retrieval supplied ten passages; `qwen4-max` answered; multiple-choice
questions were graded by exact option letter and open questions by a
`qwen4-max` judge.

| Category | Correct / total | Accuracy |
|---|---:|---:|
| C | 13 / 15 | 86.7% |
| MH | 1 / 15 | 6.7% |
| P | 15 / 15 | 100% |
| SH | 15 / 15 | 100% |
| Skill | 13 / 15 | 86.7% |
| Style | 4 / 15 | 26.7% |
| TP | 8 / 15 | 53.3% |
| Title | 13 / 15 | 86.7% |
| U | 14 / 15 | 93.3% |
| **All** | **96 / 135** | **71.1%** |

The paper's best memory-augmented overall accuracy is about 44.6%, and
vanilla Gemini-3-Flash with the full dialogue reaches 72.6%. The 71.1% pilot
is therefore in the full-context band, not a like-for-like SOTA result: the
reader and judge are Qwen4-Max, the sample is 135 of 488 topic-01 questions,
and the official Add/Search/Answer/Evaluate protocol was not used. Multi-hop
(6.7%) and style (26.7%) remain the clear failures, matching the paper's
finding that multi-hop collapses in multi-party settings.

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
- The QA pilot is 135 questions on topic 01, not the official 2,400-question
  protocol; its 71.1% must not be presented as an EverMemBench-wide score.
- The runner does not use user profiles or role-conditioned query expansion;
  EverMemBench's `U`/`Style` categories would benefit from both.
- Next: extend the QA run to all 488 topic-01 questions and topics 02–05,
  then align prompts and judge with the official pipeline before comparing
  with the published 44.6% memory-augmented band.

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
