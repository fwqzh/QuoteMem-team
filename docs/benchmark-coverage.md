# Benchmark coverage

The project tracks mainstream memory benchmarks and one team-memory
correctness suite. Results are kept separate because their readers, judges,
and scales differ.

| Benchmark | Scope | Current result | Status |
|---|---|---|---|
| [GroupMemBench](#groupmembench) | 4 domains, 715 questions, multi-party | **66.43%** (475/715) best full run, **64.90%** (464/715) fresh repeat. The optional disputed-answer check scored **67.13%** and **65.87%** on those fixed answer archives. DeepSeek-V4-Flash answers and judges. | Fresh runs and paired archive replays |
| Team Memory Score | 10 permission/correctness scenarios | **59.0**, 10/10 scenarios | run |
| [LongMemEval-S](https://arxiv.org/abs/2410.10813) | 500 questions, single-user, long sessions | 92.77% all-session@10; 436/470; token F1 0.2607 | run (retrieval + reader) |
| [LoCoMo](https://arxiv.org/abs/2402.17753) conv-26 | 138 questions, single-user | 0.3100 token F1; 4 exact | run |
| [EverMemBench](https://arxiv.org/abs/2602.01313) | 2,400 QA, multi-party, 1M+ tokens | hosted embeddings: all 5 topics evidence recall@10 **24.95% vs BM25 19.82%** (same chunks); any@10 81.46% vs 71.29%. QA all 2,400: **71.4%** (1,713/2,400); official pipeline topics 01–02: **70.5%** (676/959). DeepSeek V4.1 Flash reader, topic 01 only: full context **84.4%** (412/488, $1.53 cached), window top-10 **61.1%** (298/488), chunk4 top-10 **51.8%** (253/488). Offline evidence recall@10: windows 0.33–0.37 vs chunk4 0.19–0.21 across all five topics | retrieval + full custom QA + official 2-topic QA + one DeepSeek full-context/keyword pair; see [evermem.md](evermem.md) |
| [CoMemBench](https://arxiv.org/abs/2609.32192) | 800 workflows, typed handoffs and isolation | — | aligns with TMS, but execution-heavy (Toolathlon/SWE-bench/Lean) |
| [GroupAssistBench](https://arxiv.org/abs/2611.04867) | 50 anonymized real group chats, 1,374 L1 recall questions | 43.63% mean turn evidence recall with BM25 and neighbors vs 38.35% with BM25, 1,353 questions with available anchors | local retrieval diagnostic |

## GroupMemBench

The best retained policy opens selected original messages, finds additional
sources with local dense search and MiniLM reranking, and adds up to ten
previously unseen originals under a 1,600-token supplement budget.
Both runs use the 715 public questions at
[GroupMemBench `461f00c`](https://github.com/UCSB-NLP-Chang/GroupMemBench/tree/461f00c3e8a1a4a3a2ed5814b729014502c4702f).
Source selection, answering and judging ran afresh with
`deepseek-v4-flash-0731`. The answer cap was 8,192 tokens with one retry
for incomplete replies. Reference answers were available to the judge and
the after-run analysis.

| Question type | Best full run | Fresh repeat |
| --- | ---: | ---: |
| Temporal | 129/162 | 133/162 |
| Multi-hop | 128/182 | 122/182 |
| User implicit | 35/49 | 36/49 |
| Term ambiguity | 62/106 | 59/106 |
| Knowledge update | 55/107 | 54/107 |
| Abstention | 66/109 | 60/109 |
| **All** | **475/715 (66.43%)** | **464/715 (64.90%)** |

The fresh repeat gained 46 answers and lost 57 relative to the best run.
These are two observations of the same policy. The 80% target requires
572 correct, 97 more than the best run. EvoGroup Table 4 reports **76.51%**
for Codex with a DeepSeek-V4-Flash reader under its own evaluation protocol.
The local results establish accuracy under the protocol above. See the
[EvoGroup comparison](https://arxiv.org/html/2611.03868v1#A1.T4).

The [per-question CSV](benchmarks/groupmembench-2026-12-10.csv) contains
the public case IDs, question types and both binary verdicts.
The [best run and offline audit](acceptance.md#full-replay-with-local-minilm-supplementation)
use project commit `8f4c831`. The [repeat and paired comparison](https://github.com/fwqzh/QuoteMem-team/blob/6d98bd694d940e749aa240df628aa8808283ba7b/docs/acceptance.md#select-a-reader-for-a-fresh-715-question-replay)
use `5b53ea4`. The full local logs include the model requests, evidence
and answers. Their audit summary SHA-256 values are
`01c32a29893b9ec0fbd486854a7b15547d4f5daa2b9507094dcea7f78b316e4e`
for the best run and
`e0363a0e0e845f76896b108fa4ab3bb927a31f0ebf520f4563a5f2c7a38de113`
for the repeat.

The final 48-question paired pilot retained the full original context in
each arm. The ordinary reader scored 26/48. Adding linked quotes scored
25/48. Adding the same quotes with actor, action, object and status fields
scored 24/48. On the 16 knowledge-update cases the three arms scored
7, 7 and 4 respectively. The experiment did not improve the chosen policy.

In a separate refusal study on 27 disjoint cases with disagreement among
readers, an evidence recheck improved abstention from 3/14 to 8/14.
The answerable score stayed at 4/13. No fresh full run was made with
this policy. [Paired study and audit](https://github.com/fwqzh/QuoteMem-team/blob/1e67fa86a1eccc6e0c03de0604d3623e18212717/docs/acceptance.md#recheck-source-disagreements-before-abstaining).

### Source checks for disputed answers

The optional reader checks a concrete answer when at least one of three other
DeepSeek-V4-Flash answers explicitly says the conversation lacks evidence.
It reopens the primary reader's original message bodies. To withdraw the answer,
the reviewer must identify a source and quote a matching passage. The final
version leaves explicit calendar and duration questions with the primary
reader. The check receives the question, asker, candidate answers and scoped
messages. Only the grader uses the reference answer.

| Same 715 questions | Primary | First source check | Source check with calendar safeguard | Abstention, before → after | Other five types, before → after |
| --- | ---: | ---: | ---: | ---: | ---: |
| Best-run archive | 475 | 480 | **480/715 (67.13%)** | 66 → **71** / 109 | 409 → **409** / 606 |
| Repeat archive | 464 | 470 | **471/715 (65.87%)** | 60 → **67** / 109 | 404 → **404** / 606 |

The first check converted one correct temporal answer in the repeat archive
to a refusal. We added the calendar safeguard after seeing that regression.
It reviewed 23 cases in the best archive and 31 in the repeat. Five and seven
previously wrong answers became correct. Every previously correct answer kept
its score in both archives. One already incorrect answerable response in the
repeat changed to a refusal.

Both observations use the same 715 public questions. Each primary uses the
other primary and two earlier readers as its three alternative answers. The
evaluation reused their authenticated requests, answers and verdicts. Only
changed answers needed a new or previously recorded judgment of the exact
response. All four domains used `deepseek-v4-flash-0731` for answering and
judging. The first check used 44 new API requests at a conservatively accounted
CNY 1.983. Evaluating the calendar safeguard used zero additional calls. A
fresh deployment would also need to generate its alternatives. The combined
reader has yet to be evaluated on fresh answers or unseen questions.

The [per-question results](benchmarks/groupmembench-guarded-2026-12-10.csv)
include both primary verdicts, both candidate versions, review flags and
answer changes. The [archive replay](https://github.com/fwqzh/QuoteMem-team/blob/2cddfc54a786d9ed36051ecc4785bfcc4e845495/examples/groupmem_calendar_guard_replay.py)
reconstructs the decisions from the authenticated receipts. To enable the
same policy in the [MiniLM benchmark runner](../examples/groupmem_minilm_full.py),
pass `--disagreement-archives RUN1 RUN2 RUN3` pointing to three distinct audited
answer directories from the same model, prompt set and dataset revision.
The runner reads their answer text and seals their fingerprints in its run
protocol.

## How to read the other benchmarks

- **Team Memory Score** is the permission/correctness half. It is a project
  metric, not an external leaderboard.
- **LongMemEval and LoCoMo** are single-user recall benchmarks. They are
  useful diagnostics, not the team-memory target.
- **EverMemBench (DeepSeek arm)** uses `deepseek-flash` for both answer and
  judge, so its 84.4% and 51.8% are one-topic, self-judged numbers and are
  not comparable with the hosted rows above. The full-context cost is a
  cached-prefix figure; without cache the same run is about $54. Topic 02 and
  the top-50 ablation were cut short when that key was paused.
- **EverMemBench** is the closest public multi-party benchmark after
  GroupMemBench. Across all 2,400 questions and at the same chunk
  granularity, Team hybrid beats BM25 by 5.1 recall points and 10.2
  any-evidence points. The full QA run reaches 71.4%, 1.2 points below the
  paper's full-context Gemini number and 26.8 points above its best
  memory-augmented system, under a custom Qwen4-Max reader/judge protocol.
- **CoMemBench** measures task-conditioned memory boundaries. Its isolation
  challenge and verified handoff metrics overlap with TMS, but running it
  requires executing real tool, repository, and Lean workflows.

The component-level EverMem and GroupMem numbers added in
[evermem.md](evermem.md) and [acceptance.md](acceptance.md) are historical
local probes, not new end-to-end or full-context leaderboard runs. In
particular, 359/488 is an assembly of 322 non-TP and 37 TP component results,
not one run, and the GroupMem booster figures are failure-only subsets. Their
reader/judge protocol is stated with each number and was not independently
reproduced here.

## Reproduction

GroupMemBench and TMS commands are in
[acceptance.md](acceptance.md) and [team-memory-score.md](team-memory-score.md).
Results are generated into `bench-results/`, which is not committed.

### GroupAssistBench evidence diagnostic

The runner uses the original Chinese corpus from the [GroupAssistBench
dataset](https://huggingface.co/datasets/tencent/GroupAssistBench), released
under CC BY-NC 4.0. It accepts only the pinned transcript and item blobs.
Each question retrieves from turns earlier than its `cut_idx`. Rows that
share a turn identifier count as one turn. Reference anchors are used only
after retrieval. Of 1,374 L1 questions, 21 have anchors unavailable in the
allowed history and are reported separately.

All strategies return at most ten turns. Across the 1,353 scored questions,
BM25 with neighboring turns found every reference on 467 questions, against
409 with BM25 alone. In the 38 held-out groups, average evidence recall was
44.25% vs 38.84%. Among the 46 questions with distinct distractor anchors
in the allowed history, distractor-only matches went from four to two.
This diagnostic measures retrieval of source turns. The
paper additionally measures answer quality and use of memory with its L2
rubrics.

```sh
git clone https://github.com/Tencent/GroupAssistBench.git groupassist-source
git -C groupassist-source checkout 851911b391ac1e91a929ca709cd48da3e3576bf7
python3 -m examples.groupassist_evidence --dataset-dir groupassist-source/dataset \
  --output bench-results/groupassist-evidence.json
```
