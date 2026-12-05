# Benchmark coverage

The project tracks mainstream memory benchmarks and one team-memory
correctness suite. Results are kept separate because their readers, judges,
and scales differ.

| Benchmark | Scope | Current result | Status |
|---|---|---|---|
| [GroupMemBench](https://arxiv.org/abs/2605.14498) | 4 domains, 715 questions, multi-party | **65.73%** (470/715) with selective original reads, up from **55.94%** (400/715) with channel-day retrieval. Both arms use DeepSeek-V4-Flash for answering and judging. A separate Qwen4-Max run scored 422/715 (59.0%). | Full replays and paired retrieval probes |
| Team Memory Score | 10 permission/correctness scenarios | **59.0**, 10/10 scenarios | run |
| [LongMemEval-S](https://arxiv.org/abs/2410.10813) | 500 questions, single-user, long sessions | 92.77% all-session@10; 436/470; token F1 0.2607 | run (retrieval + reader) |
| [LoCoMo](https://arxiv.org/abs/2402.17753) conv-26 | 138 questions, single-user | 0.3100 token F1; 4 exact | run |
| [EverMemBench](https://arxiv.org/abs/2602.01313) | 2,400 QA, multi-party, 1M+ tokens | hosted embeddings: all 5 topics evidence recall@10 **24.95% vs BM25 19.82%** (same chunks); any@10 81.46% vs 71.29%. QA all 2,400: **71.4%** (1,713/2,400); official pipeline topics 01–02: **70.5%** (676/959). DeepSeek V4.1 Flash reader, topic 01 only: full context **84.4%** (412/488, $1.53 cached), window top-10 **61.1%** (298/488), chunk4 top-10 **51.8%** (253/488). Offline evidence recall@10: windows 0.33–0.37 vs chunk4 0.19–0.21 across all five topics | retrieval + full custom QA + official 2-topic QA + one DeepSeek full-context/keyword pair; see [evermem.md](evermem.md) |
| [CoMemBench](https://arxiv.org/abs/2609.32192) | 800 workflows, typed handoffs and isolation | — | aligns with TMS, but execution-heavy (Toolathlon/SWE-bench/Lean) |
| [GroupAssistBench](https://arxiv.org/abs/2611.04867) | 50 anonymized real group chats, 1,374 L1 recall questions | 43.63% mean turn evidence recall with BM25 and neighbors vs 38.35% with BM25, 1,353 questions with available anchors | local retrieval diagnostic |

## How to read this

- **GroupMemBench** is the accuracy benchmark. EvoGroup Table 4 reports
  **76.51%** for its Codex harness baseline with DeepSeek-V4-Flash as the
  reader. That is an external reference on a different protocol. The local
  results use the pinned 715 public questions and the same model for each
  run's reader and judge. See the [EvoGroup paper](https://arxiv.org/html/2611.03868#A1.T4)
  and [local protocols](acceptance.md#full-selective-original-read-replay).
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
