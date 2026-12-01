# Team Memory Score

GroupMemBench measures answer accuracy. It does not measure whether the
memory system leaked a private record, propagated a withdrawal, or kept a
Room boundary. A system can score highly on a QA benchmark while being
unsafe as team memory. The Team Memory Score (TMS) makes the two halves
explicit:

```
TMS = GroupMemBench accuracy × permission correctness rate
```

`accuracy` is the official binary accuracy over the four GroupMemBench
domains. `correctness_rate` is the pass rate of deterministic local
scenarios over the real HTTP surface. Both inputs are reproducible; the
score is not a substitute for either one.

## Why a composite

The published 68.2% GroupMemBench result and this project's 59.0% use
different reader and judge models. They are not directly comparable. More
importantly, none of the accuracy benchmarks report isolation or
retraction. A memory system that answers 68.2% of questions but exposes a
private record to a teammate fails the central team-memory requirement.
TMS makes that failure visible instead of hiding it behind accuracy.

## Scenarios

| Scenario | What it proves |
|---|---|
| `isolation` | A private memory never appears in a peer's context, history, or evidence read. |
| `alignment` | A confirmed Room decision reaches a peer without the peer asking the author. |
| `retraction` | A withdrawal removes the decision from an existing context and from a rebuilt one. |
| `grouping` | Two Rooms can hold different current values for the same key; a non-member gets `404`. |
| `audience_change` | Adding or removing a membership invalidates an old context handle (`410`). |
| `role_change` | A member promoted to maintainer gets `410` on the old handle and sees maintainer-only state after rebuild. |
| `receipt` | A withdrawal produces a signed receipt; verification succeeds and a tampered digest is rejected. |
| `idempotent_retry` | Replaying the same write returns the same revision; a different body under the same key is rejected. |
| `crash_replay` | A writer that commits and dies before replying is recovered by replay without a duplicate revision. |
| `stale_contender` | A stronger contender triggers `refresh_required`; the patch equals a full rebuild. |

Each scenario starts from an empty temporary store and runs over the same
HTTP routes a host uses. No model call is involved, so the correctness half
is deterministic and fast.

## Current result

| Component | Value |
|---|---:|
| GroupMemBench (Finance, Technology, Manufacturing, Healthcare) | 422 / 715 = **59.0%** |
| Permission correctness | 10 / 10 = **100%** |
| **Team Memory Score** | **59.0%** |
| Context build p50 / p95 (200 memories, 40 samples) | **3.2 / 3.5 ms** |
| Unchanged validate p50 / p95 | **1.1 / 1.2 ms** |
| Storage, four benchmark domains | **~0.94 GB, ~29 KB/memory** |

The accuracy files are the Qwen4-Max `message_thread_hybrid` runs in
`bench-results/*-mt-qwen4max-2k.jsonl`. The correctness scenarios run in
about twenty seconds; latency and storage add short local measurements.

Under the same definition, a hypothetical 68.2% accuracy system with any
permission failure has TMS 0; a 46.0% accuracy system with 100%
correctness has TMS 46.0. The composite rewards both properties.

## Run it

```sh
python3 -m examples.team_memory_score \
  --results bench-results \
  --json bench-results/tms.json
```

The command prints a scenario table and the score. It exits non-zero if a
scenario fails or no GroupMemBench result file is present.

## Storage

| Workspace | Memories | On-disk | Bytes / memory |
|---|---:|---:|---:|
| Finance | 12,255 | 341.3 MB | 27.9 KB |
| Technology | 11,459 | 318.8 MB | 27.8 KB |
| Healthcare | 4,386 | 140.8 MB | 32.1 KB |
| Manufacturing | 4,319 | 138.6 MB | 32.1 KB |
| Healthcare, 4-message ablation | 8,050 | 174.7 MB | 21.7 KB |

The four benchmark domains total about 0.94 GB for 32,419 memories. The
number includes SQLite pages, WAL, versions, evidence, events, and vectors.

## Limitations

- **Self-defined.** TMS is not an external leaderboard. It is a project
  metric whose scenario list and weights are visible and testable.
- **Binary correctness.** One failed scenario sets the multiplier to 0.8
  (4/5), not 0; the score is a product, not a proof of safety.
- **Small scenario set.** Crash recovery and multi-machine transport are
  covered by the service test suite but not yet by TMS.
- **Accuracy is protocol-bound.** 59.0% uses Qwen4-Max as reader and judge.
  A different reader changes the first factor, not the second.
- **No ingestion cost.** The score reports local latency and storage, but not
  the API cost of building the memory. A cost number would need a recorded
  token ledger per benchmark run.

## Roadmap

1. Add a multi-process transport check against a second physical machine.
2. Add ingestion cost per correct answer.
3. Run the same scenarios against a deliberately flat store (no Room
   boundary) to demonstrate the isolation delta.
4. Keep GroupMemBench and TMS separate in the report; never present the
   composite as a replacement for accuracy.
