# EverMemBench retrieval (topic 01)

EverMemBench is a KDD 2026 multi-party collaborative-memory benchmark:
2,400 QA pairs over multi-group dialogues with role-conditioned personas and
temporally evolving decisions. This page records the first retrieval run on
**topic 01** only. It is a retrieval-recall result, not a QA-accuracy result.

## Protocol

- Data: `EverMemBench-Dynamic`, topic `01`: 254 dates, 10,222 messages across
  three groups, 488 QA pairs.
- Gold evidence: each QA pair's `R` entries reference `date`, `group`, and a
  `message_index` list or range. We expand them to exact message IDs.
- Index: 2,829 chunks (four consecutive messages per date/group), ingested as
  one Team Room; ten passages retrieved per question.
- Baselines: BM25 over the same chunks (same ten-passage budget), BM25 over
  individual messages (ten and forty messages), and Team hybrid recall.
- Metric: message-level evidence recall@10, any-evidence@10, and
  all-evidence@10. No answer model or judge is involved.

## Results

| Retrieval | Recall@10 | Any@10 | All@10 |
|---|---:|---:|---:|
| BM25 messages, top 10 | 8.3% | 68.4% | 0.0% |
| BM25 messages, top 40 | 15.3% | 81.6% | 0.0% |
| BM25 chunks, top 10 | 19.7% | 72.3% | 0.6% |
| **Team hybrid chunks, top 10** | **22.8%** | **81.8%** | **0.6%** |

At the same chunk granularity and the same ten-passage budget, Team hybrid
improves evidence recall by **+3.2 points** and any-evidence by **+9.4
points** over BM25. The larger apparent gain against BM25 messages is partly
a granularity effect; the chunk comparison is the fair one.

Per category (Team vs BM25 chunks):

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

## What this says

- The Team Room's hybrid recall transfers to a second, independently authored
  multi-party benchmark, not just GroupMemBench.
- The gain is real but modest at the same granularity; retrieval is still far
  from solved (22.8% evidence recall, 0.6% all-evidence).
- `Title` and `C` are the weakest categories; multi-date, cross-group gold
  evidence is the main failure mode.
- This is **not** a SOTA claim against EverMemBench's published QA numbers.
  The paper reports answer accuracy with its own answer/judge models.

## Limitations and next

- One topic (488/2,400 questions). Topics 02–05 are downloaded separately and
  should be run before quoting an EverMemBench-wide number.
- Retrieval recall is a diagnostic, not the benchmark's headline metric.
- The runner does not use user profiles or role-conditioned query expansion;
  EverMemBench's `U`/`Style` categories would benefit from both.
- Next: run topics 02–05, then add the official Add/Search/Answer/Evaluate
  path with a matched answer/judge model for QA accuracy.

## Reproduce

```sh
python3 -m examples.evermem_retrieval \
  --dialogue evermem-data/dialogue.json \
  --qa evermem-data/qa_01.json \
  --state-dir bench-state/evermem-01 \
  --output bench-results/evermem-01-full.json
```

The script ingests the dialogue on first run, indexes it with the configured
embedding model, and reuses the store afterwards. `evermem-data/` is not
committed.
