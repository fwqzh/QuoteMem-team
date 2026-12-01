# Release report (working draft)

## What this project is

QuoteMem-team is a self-hosted, evidence-backed shared-memory service for
multi-agent teams. It owns the correctness layer: Room-scoped visibility,
immutable shared snapshots, withdrawal cascades, audience-change invalidation,
signed receipts, and a read-only State View with logical validity intervals.

## Benchmark summary

| Benchmark / metric | Result | Protocol |
|---|---:|---|
| GroupMemBench, 4 domains, 715 questions | **59.0%** (422/715) | Qwen4-Max reader/judge, ten passages |
| EverMemBench retrieval, 2,400 questions | **24.95%** recall@10 vs BM25 19.82% | same 4-message chunks, ten passages |
| EverMemBench QA, custom protocol, 2,400 questions | **71.4%** (1,713/2,400) | Qwen4-Max, custom prompt, ten passages |
| EverMemBench QA, official pipeline, topics 01–02 | **70.5%** (676/959) | official Add/Search/Answer/Evaluate, Qwen4-Max |
| Team Memory Score | **59.0**, 10/10 correctness | TMS formula, local HTTP |
| Context latency | build p50 ~3 ms; validate p50 ~1 ms | 200 memories, 40 samples |

Reference points: the GroupMemBench paper's strongest baseline is 46.0%;
EverMemBench's best memory-augmented QA is about 44.6%, and vanilla
Gemini-3-Flash with the full dialogue reaches 72.6%.

## What can and cannot be claimed

Can claim:

- On EverMemBench, Team memory's retrieval evidence recall beats a same-budget
  BM25 baseline across all five topics.
- On the official EverMemBench pipeline (topics 01–02), 70.5% is 25.9 points
  above the paper's best memory-augmented band, with ten retrieved passages.
- On GroupMemBench, 59.0% is 13 points above the paper's strongest baseline,
  with a different reader/judge protocol.
- TMS 59.0 with 10/10 correctness; all four hard properties are covered.
- Official-protocol error analysis shows retrieval is not the main remaining
  bottleneck: OE has gold evidence for 147/153 questions and only 60 correct;
  TP has gold for 60/60 and 20 correct; MH has gold for 44/50 and 3 correct.
  Reader-side extraction and reasoning are the next lever.

Cannot claim:

- Official EverMemBench SOTA: the full 2,400-question official run was not
  performed; vanilla full-context Gemini is still 2.1 points above the
  official topics 01–02 result.
- Official GroupMemBench SOTA: the 68.2% result uses a different reader and
  judge.
- That TMS 59.0 is an external leaderboard score; it is a project metric.

## Current blocker (2026-12-02)

The Bailian API account returned `Arrearage: Access denied` for both
`qwen4-max` and `qwen-flash`. All further chat and embedding calls are
therefore paused. Results are frozen at:

- EverMemBench custom QA, all 2,400 questions: **71.4%**.
- EverMemBench official QA, topics 01–02: **70.5%** (676/959).
- EverMemBench retrieval, all 2,400 questions: 24.95% vs BM25 19.82%.
- GroupMemBench: **59.0%** (422/715).
- Team Memory Score: **59.0**, 10/10 correctness.

Official topics 03–05 and a full official 2,400-question run require the
account to be topped up or a replacement credential. No further benchmark
runs should be attempted against the current key.

## Repository state

- `main` only; `archive/rooms-phase` is a rollback tag.
- `bench-results/`, `bench-state/`, `evermem-data/` and `evermem-source/`
  are ignored and not part of the release.
- The EverMemBench adapter template lives in `integrations/evermem/`.

## Reproduce

- GroupMemBench: `docs/acceptance.md`.
- EverMemBench retrieval and custom QA: `docs/evermem.md`.
- Team Memory Score: `docs/team-memory-score.md`.
- Official pipeline: `integrations/evermem/README.md`.
