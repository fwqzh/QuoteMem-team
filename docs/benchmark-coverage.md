# Benchmark coverage

The project tracks mainstream memory benchmarks and one team-memory
correctness suite. Results are kept separate because their readers, judges,
and scales differ.

| Benchmark | Scope | Current result | Status |
|---|---|---|---|
| [GroupMemBench](https://arxiv.org/abs/2605.14498) | 4 domains, 715 questions, multi-party | 422/715 = **59.0%** binary accuracy (Qwen4-Max reader+judge) | run |
| Team Memory Score | 10 permission/correctness scenarios | **59.0**, 10/10 scenarios | run |
| [LongMemEval-S](https://arxiv.org/abs/2410.10813) | 500 questions, single-user, long sessions | 92.77% all-session@10; 436/470; token F1 0.2607 | run (retrieval + reader) |
| [LoCoMo](https://arxiv.org/abs/2402.17753) conv-26 | 138 questions, single-user | 0.3100 token F1; 4 exact | run |
| [EverMemBench](https://arxiv.org/abs/2602.01313) | 2,400 QA, multi-party, 1M+ tokens | hosted embeddings: all 5 topics evidence recall@10 **24.95% vs BM25 19.82%** (same chunks); any@10 81.46% vs 71.29%. QA all 2,400: **71.4%** (1,713/2,400); official pipeline topics 01–02: **70.5%** (676/959). DeepSeek V4.1 Flash reader, topic 01 only: full context **84.4%** (412/488, $1.53 cached), window top-10 **61.1%** (298/488), chunk4 top-10 **51.8%** (253/488). Offline evidence recall@10: windows 0.33–0.37 vs chunk4 0.19–0.21 across all five topics | retrieval + full custom QA + official 2-topic QA + one DeepSeek full-context/keyword pair; see [evermem.md](evermem.md) |
| [CoMemBench](https://arxiv.org/abs/2609.32192) | 800 workflows, typed handoffs and isolation | — | aligns with TMS, but execution-heavy (Toolathlon/SWE-bench/Lean) |

## How to read this

- **GroupMemBench** is the accuracy benchmark. The published strongest
  baseline is 46.0% with GPT-5; a later system reports 68.2% under a
  different reader and judge. The 59.0% here uses Qwen4-Max for both roles
  and is not directly comparable to either.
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

## Reproduction

GroupMemBench and TMS commands are in
[acceptance.md](acceptance.md) and [team-memory-score.md](team-memory-score.md).
Results are generated into `bench-results/`, which is not committed.
