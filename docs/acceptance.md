# Implementation acceptance record

## v2 P0 onboarding and validation

- `join` provisions all requested identities in one SQLite transaction and
  emits a separate DSH stdio configuration for each identity. A conflict rolls
  back the whole batch while existing credentials retain access. The demo uses
  five MCP processes and the existing role audience for the four read and
  withdrawal checks. Project-room acceptance follows in P1 and P2.
- Unchanged validation advances through the sequence it read. Its short write
  transaction matches the context generation and never moves a proof backward.
  A write committed between the read and the checkpoint is checked on the next
  request. Schema migration 5 adds source IDs and replaces the evidence event
  triggers atomically, with a failure-injection test for rollback.
- A known withdrawal or restriction can skip full selection when the cutoff
  exists and the source is independent of the selected revisions and their
  transitive dependencies. A missing cutoff, a legacy event with no source ID,
  or evidence feeding a task lineage requires a full selection.
- Local validation over 150 repetitions after catch-up measured p50 of 0.777 ms
  at zero unrelated events and 0.828 ms at 130 events, a 6.6% increase. The
  read-only control measured 1.791 ms at 130 events. At 1,000 events, p50 was
  0.872 ms with the checkpoint and 6.102 ms for the read-only control. These
  timings exclude HTTP transport.
- All 46 Python tests, including live Pi, Caddy and QuoteMem processes, passed
  locally. Seed 742 compared 1,100 context results with full selection and found
  no differences, missed changes or unauthorized records.

## v2 P1 rooms and audience snapshots

- One principal belongs to both backend and frontend. The same key has an
  independent current version in each room. A backend-only member sees no
  frontend items, history, or evidence, and known-inaccessible IDs produce
  the same response as missing IDs. A cross-room derivation is rejected.
- The audience record binds role and room membership to a committed change
  sequence. Both validate and refresh return `410 context_audience_changed`
  after a grant, removal or role change. Removing and re-adding a membership
  cannot bring back an old handle. An open read transaction observes the old
  authorization and old content in the same SQLite snapshot.
- Migration 6 creates the default room and enrolls existing workspace members.
  It replaces the old role-only context record transactionally and invalidates
  handles issued before the upgrade. Failure restores the previous schema.
- The room CLI created, enrolled, listed and removed a member in an isolated
  database. The five-client demo now runs against `room:backend`. Seed 742
  compared 1,100 results with full selection, including 14 context rebuilds
  over seven membership changes, with zero divergent or unauthorized results.

## v2 P2 confirmed snapshots and evidence modes

- A proposed room decision appears in the author's history. A peer receives
  the same response for its unconfirmed ID as for a missing ID. Confirmation
  promotes the exact version, and a retry does not move the head again.
  The head epoch rejects old drafts even when a withdrawal leaves the key empty.
- A declared source cannot justify a shared proposal without an explicit
  override. A verified binding or an approved declared assertion keeps its
  provenance for the reader. Attestation responses omit source and quote fields.
- Sharing an owned private version copies only the permitted evidence fields.
  The copy becomes visible after confirmation and keeps the old assertion after
  private edits. Withdrawing the original evidence hides copies and their
  dependent memories in the same transaction. The project-room write path
  requires this publication process even when the caller also uses tasks.
- Migration 7 keeps the existing memories and versions. It rolls back evidence
  and version fields, the pointer event schema and the schema version on failure.
- All 52 Python tests passed, including real Pi, Caddy and QuoteMem processes.
  The five-client demo ran proposal, confirmation and withdrawal through a
  project room. Seed 742 matched full selection for all 1,100 reads, including
  14 expected audience rebuilds, with zero unauthorized outputs.

## v2 P3 DeepSeek Harness MCP bundle

- The Python wheel carries the manifest, configuration-only patch, icon and
  English and Chinese metadata. `join` reports that bundle and each device's
  connection settings. `quotemem-team dsh-bundle` finds the local installation.
- Installed the bundle through DSH 0.2.2-rc.5 in a disposable headless profile.
  An isolated Messages API fixture drove three independently authenticated
  DSH sessions. Their actual tool results verified identity, a confirmed room
  decision and its expandable source, identical failures for missing and
  forbidden records, cascading withdrawal, and private isolation.
- All 53 Python tests passed with DSH, Pi, Caddy and QuoteMem enabled locally.
  The seeded replay and five-client demo also passed. Set `DSH_BIN` to the
  installed DSH CLI to reproduce the bundle test. This run exercised the
  CLI installation and tool flow. Desktop settings remain an independent
  usability check.

## v2 P4 DeepSeek Harness native bundle

- Real DSH 0.2.2-rc.5 sent a new session's shared decision to the scripted
  model without a tool call. The matching provider request contained exactly
  one managed shared block. The next request on the same session after
  withdrawal omitted the old decision. A separate tool-loop check exercised
  withdrawal between two requests in the same turn.
- `agent/pre-step` prepares the query and scoped view. The LLM stream hook
  replaces only this plugin's shared data on the outgoing request. Tests keep
  the personal QuoteMem message source and unrelated runtime sections. The
  shared-only selector stays bound to the context and rejects stale patches.
- The real DSH Web composer slot displayed a pending and confirmed version.
  The author opened a recipient's delivery record, confirmed the pending
  version, and withdrew the confirmed one. The panel uses the Host's command
  channel, whose responses also appear in the author's conversation. The
  authority for delivery history is the SQLite `context_id` and generation.
- Full selection matched 2,640 replay results across seeds 742 and 3619,
  including 42 audience rebuilds and the decision fallback selector. No
  unauthorized results or freshness misses appeared. All 56 Python tests
  ran with live DSH, Pi, Caddy and QuoteMem. Three Node tests passed.
- Both bundles and their metadata were verified from a clean wheel install.
  The delivery migration rolls back its table and selector changes together.
  A database created by the original `97236b0` service upgraded to schema 8
  with both member credentials, valid foreign keys and private isolation.
- Warm validation p50 was 0.823 ms with zero unrelated events and 0.826 ms
  after 130, a 0.4% increase. The 130-event read-only control took 1.802 ms.
  Each value is the median of 150 local checks after catch-up.

This record maps the design scenarios to the current implementation. It
reports local software conformance and distinguishes it from deployment and
model-behavior results.

| Trace | Verified behavior | Remaining coverage |
|---|---|---|
| T1 Selective sharing | Separate credentials and team, private, and named-role scopes. Evidence, memory, history and lesson feedback use the current audience. Derivation rejects broader publication. | Multiple roles per principal and per-object grants. |
| T2 Concurrent correction | Threaded same-revision CAS test and evidence/memory replay. A writer process exits after SQLite commits and before sending the HTTP response; replay returns the existing revision without a second event. | Machine or disk loss outside SQLite's local durability model. |
| T3 Supersession and restriction | History includes superseded authorized revisions. Restriction removes evidence, history and active context. | More fine-grained per-role evidence policies. |
| T4 New contender | Fresh and lower-ranked contenders, hidden documents, exact byte budget, refresh differentials, bilingual ranking and a required key that becomes available after a team publish. Optional hybrid recall finds a paraphrased Room record, falls back to keywords on provider failure, and still refreshes away a withdrawn record. | Large hybrid Rooms and broader evaluation. |
| T5 Withdrawal cascade | Recursive local withdrawal plus real QuoteMem add, provenance, forget and reconciliation with local providers. A worker exits after upstream forget and before committing its local receipt. A second process waits for the lease to expire and recognizes the already forgotten source. | Concurrent lease rollover with a still-running worker. |
| T6 Read boundaries | SQLite transaction snapshot, context expiration, journal-compaction fallback and full revalidation after a ranking upgrade. A role change requires a new context. | External projection epochs and configurable selection policies. |
| T7 Runtime interoperability | A separate stdio MCP writer changes shared state between two real Pi model requests. Pi receives exactly one current block. Stale generation rejection and adapter failure behavior are covered. | Real validation of other optional host adapters. |
| T8 Top-K replacement | Exact cutoff reuse for later insertions and full selection fallback after a selected item is removed. | Retained candidate-buffer refill and exhaustion proof in the service. |
| T9 Guarded writes | Completed prerequisites and absence of unfinished visible tasks with specified labels are checked inside task commit. Tests cover a blocker committed before a contribution, a new task created afterward, and a hidden blocker. | Custom registered predicates and other aggregate types. |
| T10 Restrict then replace | A snapshot opened before role loss sees only old content even after newer content commits. Fresh calls enforce the current role and refuse disabled credentials. Rotation preserves the principal's private state. | Policies with multiple role assignments or per-object grants. |
| T11 Shared workspace | Independent clients exchange task and artifact versions. With Caddy enabled, the Codex, Pi, and DSH acceptance test shares and withdraws evidence through a certificate-verified endpoint with distinct host profiles and credentials. | Separate physical machines and external artifact resolution drill. |
| T12 Task reassignment | Generation and expiring assignment lease fence stale contributions before and after takeover. Missing or corrupted local input or output bytes prevent attestation. | Automated revocation after external object loss. |
| T13 Independent contributions | Separate tasks commit concurrently without rejecting an unrelated update. In a paired replay, dependency-aware commit accepts both and a workspace-clock control accepts one. | Timing comparison under concurrent agent workloads. |
| T14 Combined conflict | Both report/data commit orders prevent a stale report. A write-key-only control exposes the stale report in both orders. A batch that invalidates one of its own memories rolls back. Explicit retirement clears dependent heads and affected task memories. | Verified multi-artifact replacement as one composite operation. |
| T15 Lost reply | Contribution replay deduplicates by operation ID; failed writes roll back. An HTTP memory write is replayed across a forced process exit. | External artifact orphan cleanup and machine loss. |
| T16 Proposal adoption | One task per proposal and authorization over source and replay. An MCP process discovers shared tasks; the HTTP path filters restricted and foreign tasks before pagination and supports claiming a visible result. | Product workflow with more hosts and roles. |
| T17 Reusable lessons | Lesson applicability and limitations appear in context. A second task records feedback for the exact old revision. After the lesson is updated, the context changes while feedback remains versioned and access-controlled. | Broader evaluation of whether consumers correctly apply applicability criteria. |
| T18 Receipt after restriction | Replays reauthorize task, source, exact memory revision, proposal and feedback. Role loss denies replay of a contribution containing a restricted memory. | Partial replay of visible fields and retention testing. |
| T19 Verification reuse | Unrelated change preserves exact receipt. Request or rule change requires revalidation. A Unix operator CLI hashes real input and output files. Retiring an input after issuance invalidates the contribution. | External CI attestation. |

## Reproduce

```sh
python3 -m unittest discover -s tests -v
node --test adapters/pi/test.mjs tests/dsh_native.test.mjs
python3 -m examples.two_agents
python3 -m examples.compare_contributions
python3 -m examples.replay_validation --seed 742
python3 -m examples.replay_validation --seed 3619
python3 -m examples.benchmark_validation --records 1000 --rounds 30
```

To exercise both installed processes, set `PI_BIN` and `QUOTEMEM_LIVE_BIN` to
their executables and run the same Python suite. Both tests use temporary
state and local scripted providers. The benchmark measures the ranking fast
path in a sparse-write workload. It is not a claim about general harness
latency or large deployments.

### Single-user LoCoMo-Refined results

The local comparison used all 138 questions in `conv-26` from the pinned
LoCoMo-Refined revision `887091190789e8d6760e70b9edd696539923dc4f`. All
arms used a retrieval cap of 10, `qwen-flash` for answers, and the
same local answer token F1 scorer. Native QuoteMem 0.3.3 used its `lean-local`
ingestion path and the `deepseek-v4.1-flash-1017` model alias. Its resumed
replay completed all 28 writes and all 138 searches with HTTP 200.

| Retrieval | Answers | Token F1 | Exact matches |
|---|---:|---:|---:|
| Team keyword | 138 / 138 | 0.1921 | 1 / 138 |
| Team hybrid, previous release | 138 / 138 | 0.2654 | 3 / 138 |
| Native QuoteMem | 138 / 138 | 0.3045 | 3 / 138 |
| Team hybrid, separate query and document embeddings | 138 / 138 | 0.3100 | 4 / 138 |

On the 137 annotated `conv-26` questions, the previous hybrid ranker found
at least one source for 88 questions and all sources for 76. The new ranker
found at least one for 115 and all for 103. It was selected using the separate
`conv-41` conversation. On the additional `conv-30` conversation, full
evidence recall improved from 48/72 to 53/72 and answer F1 rose from 0.291
to 0.319. The native comparison covers `conv-26`. This is a local test of
one conversation with the same answer model and scoring protocol.

With the retrieved passages held fixed, three independent model passes
averaged 0.3136 F1 for the new Team ranker and 0.2994 for Native QuoteMem.
Every pass answered all 138 questions. A hosted reranker recovered more
annotated evidence in the separate retrieval experiment. The tuned
single-pass blend scored higher than reranking on both conversations in
that experiment and requires one query embedding request.

All ten withdrawal cases removed the target, preserved unrelated items, and
verified the receipt. A separate DeepSeek V4.1 Flash run checked two
synthetic records in one DSH session. After withdrawal, the next model
request omitted the target and retained the control record. The model
returned `UNKNOWN` for the target and still answered the control question.

See [the single-user trial](deletion-receipt.md#run-a-single-user-amlb-trial).

### LongMemEval-S evidence and answer export

The runner validates the cleaned LongMemEval-S input using the pinned
QuoteMem benchmark manifest. It covers all 500 questions by default,
including 30 abstention questions. Retrieval metrics use the 470
questions with source evidence. The visible-turn metric counts a turn
only if its complete text reaches the reader under the context budget.

| Retrieval and context packing | All evidence sessions in top 10 | All annotated turns visible |
|---|---:|---:|
| Session BM25 | 423 / 470 | 265 / 470 |
| Session and passage rank fusion | 426 / 470 | 265 / 470 |
| Rank fusion with focused turns | 426 / 470 | 382 / 470 |
| Frozen query decomposition with session and passage fusion | 436 / 470 | 269 / 470 |
| Frozen query decomposition with fusion and focused turns | 436 / 470 | 383 / 470 |

Install `rank-bm25==0.2.2` for this example. The run above used ten
sessions and a content budget of 40,000 characters per question.

```sh
python3 -m examples.longmemeval --sources /path/to/quotemem/benchmarks/sources.json \
  --dataset /path/to/longmemeval_s_cleaned.json --output longmem-results --focus-turns
```

Add `--answer-model` and set `AML_ANSWER_API_KEY` to produce hypothesis
JSONL files in the [official evaluation format](https://github.com/xiaowu0162/LongMemEval#-testing-your-system).
The answer-overlap diagnostic and the evidence metrics measure different
stages. Use the benchmark's evaluator and a matched model configuration
for end-to-end accuracy comparisons.

On a 35-question stratified pilot, using Qwen Flash to answer and to apply
the upstream judging rubric, session BM25 answered 16 correctly, session
and passage fusion answered 19 correctly, and focused turns answered 21
correctly. The complete-cohort retrieval run is separate from this pilot.
`--answer-arm` selects a single arm for scoring. For deterministic
retrieval arms, `--resume-hypotheses` reuses answers from the same source,
retrieval budget, and reader model.
The full focused-turn reader run produced 499 responses for 500 questions.
One prompt received the provider's content inspection rejection, including
on retry. The local token F1 of 0.2607 includes that missing answer as zero.

The best session-all@10 result above is 92.77%. A
[published LongMemEval-S retrieval point of reference](https://memhouse.org/benchmarks/)
reports 97.2% on the 470-question strict all-session metric.

### Hybrid recall and refresh on one machine

The benchmark uses ready-to-search 1,024-dimensional vectors and a fixed
query on an arm64 Mac. Each size ran 20 repetitions in the local authority.
Times exclude HTTP and embedding requests. The before measurements use the
previous hybrid ranker and full selection on every context check.

| Room memories | Selection P95 before / after | Validation P95 before / after | Unchanged refresh P95 before / after |
|---:|---:|---:|---:|
| 1,000 | 66.51 / 24.64 ms | 65.33 / 0.65 ms | 65.91 / 0.25 ms |
| 10,000 | 736.73 / 273.11 ms | 721.48 / 0.69 ms | 715.75 / 0.33 ms |
| 50,000 | 4,810.44 / 1,571.87 ms | 4,639.69 / 2.62 ms | 4,579.47 / 0.42 ms |

```sh
python3 -m examples.benchmark_room_index --hybrid --sizes 1000 10000 50000 --repetitions 20
```

The benchmark checks Room boundaries and that a refreshed context removes
withdrawn evidence while retaining eligible results. Exact vector selection
still examines the selected Room's indexed vectors when their contents have
changed.

On 12 Technology questions against 11,459 saved GroupMemBench chunks,
scoring keywords directly from the projected postings reduced the local
keyword median from 1,254 ms to 354 ms and the hybrid median from 1,089 ms
to 287 ms. All 213 exported Technology questions returned identical
ordered passages before and after this change in both modes. These
measurements use cached query vectors and exclude model calls.
During embedding backfill, only the revisions in the just-embedded batch
are rechecked before writing vectors. In 16 batches of 40 revisions from
the same Room, the median authority recheck went from 139 ms to 59 ms.
The batch check applies the same withdrawal and lineage rules as the full
scan.

### Multi-party memory benchmark

The [GroupMemBench](https://github.com/UCSB-NLP-Chang/GroupMemBench) runner
loads the full Healthcare transcript at a pinned revision. It groups
consecutive messages by channel and preserves speaker, role, and timestamp.
Readers use distinct Team accounts in one shared Room. The default pilot
uses up to the first four questions in each of six categories. Both arms
use the same local token F1 scorer, answer model, and ten-chunk cap. The
runner allows the brief answer `I do not know` on abstention questions.
The upstream benchmark uses a different judge.

The local pilot used all 30,000 messages in 10 channels, stored as 3,753
chunks. Six readers asked 22 questions. With `qwen-flash`, keyword recall
scored 0.2455 F1 and hybrid recall scored 0.2703 F1. Each arm answered all
22 questions with 2 exact matches.

The full Healthcare run covered 130/130 questions. All rows use
`qwen-flash` and the same local token F1 scorer.

| Retrieval | F1 | Exact matches |
|---|---:|---:|
| Published BM25 retrieval, ten individual messages | 0.2853 | 22 / 130 |
| BM25 control, ten chronological chunks | 0.3471 | 20 / 130 |
| Team keyword, ten chronological chunks | 0.3446 | 18 / 130 |
| Team hybrid, ten chronological chunks | 0.3573 | 21 / 130 |
| Team hybrid, ten reply-aware chunks | 0.3746 | 20 / 130 |
| Team hybrid plus hosted reranking, ten chronological chunks | 0.3770 | 22 / 130 |
| Team hybrid plus hosted reranking, ten reply-aware chunks | 0.3843 | 21 / 130 |

The published GroupMemBench paper measures binary accuracy across four
domains with GPT-5 as answer model and judge. The local comparison uses
one domain and reports token overlap. See the [paper](https://arxiv.org/abs/2605.14498).

#### Upstream binary accuracy

The paper's QA loop is available through `examples.groupmem_judge`. On
Healthcare (130 questions, `qwen4-max` for answering and judging, ten
passages, pinned upstream prompts), the first run scored 39.2%. Two
answer-extraction defects inflated the failure count: the upstream loop
caps the answer at 512 tokens, so a reasoning model can exhaust the
budget before writing its `Final:` line (20 empty answers), and truncated
output leaves the reasoning block as the answer (18 cases). Passing
`--answer-max-tokens 2048` fixes both; the same contexts then scored
61/130 (46.9%):

| Category | Correct / total | Accuracy |
|---|---:|---:|
| Abstention | 13 / 19 | 68.4% |
| Multi-hop | 23 / 48 | 47.9% |
| Knowledge update | 7 / 17 | 41.2% |
| Temporal | 13 / 37 | 35.1% |
| Term ambiguity | 3 / 7 | 42.9% |
| User implicit | 2 / 2 | 100% |
| **All** | **61 / 130** | **46.9%** |

A second arm annotates each message with its weekday and resolves
relative dates (`today`, `tomorrow`, weekday names) against the message
timestamp. It scored 62/130 (47.7%): knowledge update rose to 8/17
(47.1%) and temporal to 14/37 (37.8%), while multi-hop fell to 21/48
(43.8%). The annotation is therefore a candidate for a question-intent
router, not a global default.

The same runner covers all four domains (715 questions). All rows use
Qwen4-Max for answering and judging, ten passages, and the message-thread
hybrid arm:

| Domain | Correct / total | Accuracy |
|---|---:|---:|
| Finance | 132 / 214 | 61.7% |
| Technology | 130 / 213 | 61.0% |
| Manufacturing | 99 / 158 | 62.7% |
| Healthcare | 61 / 130 | 46.9% |
| **All four domains** | **422 / 715** | **59.0%** |

Category totals across the four domains: abstention 87/109 (79.8%),
multi-hop 107/182 (58.8%), temporal 93/162 (57.4%), user-implicit
34/49 (69.4%), knowledge update 53/107 (49.5%), and term ambiguity
48/106 (45.3%). Healthcare is the outlier; its raw hybrid arm scored
59/130 (45.4%) and the annotated arm 62/130 (47.7%), so the
message-thread mixture is still the best single arm there.

A role/recency hint pilot on 20 Finance questions did not improve the
reader: term ambiguity scored 3/10 with the hint versus 4/10 without it,
and knowledge update stayed at 6/10. The hint is not part of the default
protocol.

These numbers use Qwen4-Max, not the paper's GPT-5, and are not directly
comparable to published GroupMemBench scores. The paper's strongest
baseline is 46.0%; a later system reports 68.2% under a different judge.

### State and reader ablations (Healthcare subset)

| Variant | Knowledge update | Term ambiguity |
|---|---:|---:|
| Qwen4-Max baseline | 7 / 17 | 3 / 7 |
| Keyword state prepended | 6 / 17 | 2 / 7 |
| LLM summary state in top-10 | 6 / 17 | 2 / 7 |
| State-guided second retrieval | 4 / 17 | 3 / 7 |
| Two-pass evidence extraction | 5 / 17 | 1 / 7 |
| Qwen4-Max reader, 4096-token answer budget | 6 / 17 | 1 / 7 |
| Agentic one-search navigation | 5 / 17 | 1 / 7 |
| Four-message chunks instead of eight | 6 / 17 | 2 / 7 |
| Same answers re-judged by Qwen3.8-Max | 3 / 17 | 2 / 7 |
| LLM rerank of Team + BM25 union | 5 / 17 | 1 / 7 |
| GLM-5.3-Prime reader, Qwen4-Max judge | 6 / 17 | 1 / 7 |

### Controlled retrieval comparison (Healthcare, 24 hard questions)

The same Qwen4-Max reader and judge, the same 17 knowledge-update and 7
term-ambiguity questions, and the same ten-passage budget:

| Retrieval | Knowledge update | Term ambiguity | Total |
|---|---:|---:|---:|
| BM25 messages (`keywords` arm) | 4 / 17 | 0 / 7 | 4 / 24 |
| Team message-thread hybrid | 7 / 17 | 3 / 7 | **10 / 24** |

This is the controlled evidence that the memory layer adds value over
lexical retrieval on the hardest categories, independent of the reader
model. The 59.0% all-domain number and the published 68.2% use different
reader/judge protocols and are not directly comparable.


```sh
git clone --filter=blob:none --no-checkout https://github.com/UCSB-NLP-Chang/GroupMemBench.git groupmem-source
git -C groupmem-source config core.autocrlf false
git -C groupmem-source sparse-checkout set data/final/Healthcare questions/Healthcare
git -C groupmem-source checkout 461f00c3e8a1a4a3a2ed5814b729014502c4702f
python3 -m examples.groupmem --dataset-dir groupmem-source --output groupmem-results.json --semantic
```

The checkout must keep the pinned files byte-for-byte: `examples.groupmem.verified`
checks each file's Git blob SHA-1. On Windows, set `core.autocrlf=false` before
the checkout (and `PYTHONUTF8=1` for the Python process) so Git does not
rewrite LF line endings; a CRLF checkout fails the blob check. Include
`baselines` and `prompts` in the sparse checkout when running the scorer.

Set `AML_ANSWER_API_KEY` and `TEAM_SEMANTIC_EMBED_KEY` before running.
Use `--per-type 0` to evaluate all questions for a domain. Pass
`--domain` for Finance, Healthcare, Manufacturing, or Technology after
including that domain's data and questions in the checkout. The four
verified question sets contain 715 questions. Pass `--threaded` to group linked
replies at ingestion. Pass `--rerank` with `GROUPMEM_RERANK_API_KEY` to
also measure a hosted reranker over up to 30 authorized candidates. The
result file includes each question and score. Use `--state-dir` to
keep an isolated index and resume after provider rate limits.

To run the published BM25 retrieval method with the same local scoring,
install `rank-bm25==0.2.2` and pass `--bm25-only`. Add
`--bm25-unit chunk` to give the BM25 control the same chunks as Team.

To score with the paper's QA loop, add `--export-contexts` to the retrieval
run. Include `baselines` and `prompts` in the pinned upstream checkout
and install its reader dependencies. The separate scorer checks the
upstream files and exact question coverage before running.

```sh
python3 -m examples.groupmem_judge --dataset-dir groupmem-source --upstream groupmem-source \
  --contexts groupmem-contexts.json --arm hybrid --output groupmem-judged.jsonl
```

The scorer defaults to GPT-5 for both answering and judging. DeepSeek
replays default to 8,192 answer tokens and retry empty answers once with
thinking disabled. Verdicts have their own budget and use non-thinking
mode when judged by DeepSeek. Both budgets are included in the summary.
Use `--workers` for independent question batches. With alternate models,
report their names alongside the result. Query decomposition is available
in both runners via `--plan-model`. Use `--plan-file` to freeze and reuse
the generated queries. On the 24-question Technology
pilot, hybrid recall scored 0.3288 local F1, hosted reranking scored 0.2964,
and query decomposition plus reranking scored 0.3137.

For cheap probe runs, `--categories` accepts comma-separated category
prefixes and an optional `prefix:N` count, and `--ids` accepts a file with one
case ID per line. The two selectors are mutually exclusive. Selection keeps
the pinned question order, rejects unknown IDs, invalid counts and empty
matches with an explicit error, and lets a subset bundle cover only the
selected cases. Judge runs without `--ids`/`--categories` keep the old strict
contract: the passage arm must match the pinned question set exactly and may
not contain extra IDs. Subset runs validate that every selected ID/prefix is
present in the arm.

The offline lesson booster is opt-in and portable:

```sh
python3 -m examples.groupmem_lessons --corpus <domain-corpus.json> \
  --baseline <existing-contexts.json> --arm message_thread_hybrid \
  --dataset-dir groupmem-source --failed-from <judged.jsonl> \
  --categories term_ambiguity --output <booster.json>
```

It selects only explicitly failed judged cases, keeps the strongest baseline
arm's first six passages, appends at most four de-duplicated lesson records
with original channel/timestamp/author citations, and never exceeds ten
passages. Topic-family lesson records require a bounded retrospective marker;
a named phase/project record is itself a retrieval anchor and may qualify
without a marker. A marker-only record still needs at least three term
overlaps or a domain abbreviation. The capitalized project anchor remains
case-sensitive so ordinary lowercase phrases do not qualify, and the marker
bonus keeps marker-bearing phase/project records ahead in ranking without
filtering markerless ones. Lesson retrieval uses phase/project names, topic
terms and domain abbreviations; it never reads the case's answer or gold
labels. The report preserves the baseline bundle's
revision, domain and per-type coverage; `--domain`, when supplied, must match
the bundle. Every requested failed case must have baseline passages, so a
missing baseline is an error rather than a lessons-only replacement. Both the
booster and its `<booster.json>.ids` companion must be new alias-free paths and
are created exclusively; the `.ids` file is for `examples.groupmem_judge
--ids`.

Historical failure-only component evidence, not a new full-domain run and not
reproduced here: the Finance term-ambiguity booster moved 17/45 to 18/45, and
the Healthcare term-ambiguity probe moved 0/7 to 2/7. The policy-ledger (D)
and decision-ledger (F) experiments are not promoted: D's scoring is
incomplete and F was net-neutral.

The following runs used Qwen Flash with the upstream prompts for both
answering and judging. Each arm used up to ten passages.

| Domain | Message BM25 | Thread hybrid | Message and thread hybrid |
| --- | ---: | ---: | ---: |
| Technology | 100 / 213 | 90 / 213 | 103 / 213 |
| Healthcare | 57 / 130 | 42 / 130 | 53 / 130 |
| Manufacturing | 71 / 158 | 57 / 158 | 67 / 158 |
| Finance | 104 / 214 | 109 / 214 | 116 / 214 |
| All four domains | 332 / 715 (46.43%) | 298 / 715 (41.68%) | 339 / 715 (47.41%) |

Pass `--threaded --semantic --message-thread` to reproduce the last
arm. It keeps the six highest-ranked threads and fills the remaining
passage slots with distinct BM25 messages. Across all four domains,
the mixture answered 48 of 107 knowledge-update questions correctly,
compared with 38 for message BM25. On abstention, it answered 69 of
109 correctly, compared with 82 for BM25. In the paired comparison,
108 questions were correct only with the mixture and 101 only with
BM25 (exact two-sided McNemar p = 0.68). The paper's accuracy is based
on a separate GPT-5 configuration.

Add `--focus-turns` to score a second mixture that keeps a contiguous
three-turn window around the strongest question terms, with the original
channel and source reference. On Healthcare it averaged 5,522 passage
characters per question, compared with 10,193 for the full mixture. It
answered 54 of 130 questions correctly using the same reader and judge.
On Manufacturing, the focused mixture averaged 5,517 characters
compared with 10,453 for the full mixture. It answered 66 of 158 correctly.

An offline replay selected the message BM25 answer for explicit date or
deadline questions and the mixed answer for the remaining questions. The
rule used question text and reused the fixed predictions. It scored
345 of 715 overall, with 237 of 502 on the three domains outside the
Technology development set. A separate experiment attached at most four
direct replies or parent messages to the ranked BM25 passages. It scored
57 of 130 on Healthcare and 64 of 158 on Manufacturing.

### Decision update evidence

The `update_trails` arm looks for missing decision evidence when a question
asks about a current or revised plan. It starts from lexical matches and
message identifiers from the initial retrieval. It considers direct replies
and nearby turns, then returns up to two original quotes with their channel,
timestamp, author, and message ID. Revision and commitment language affect
ranking. The original first three passages are reserved, and the result
stays within the original byte budget and ten-passage limit.

The input is the pinned public transcript and the original passage export.
Routing uses the text of the question. Retrieval uses message content,
author, role, channel, time, message ID, and reply ID. Ground truth and
synthetic decision labels stay outside retrieval. This arm runs in the
benchmark, where the domain transcript is available to the evaluator.

```sh
python3 -m examples.groupmem_updates --dataset-dir groupmem-source \
  --baseline bench-results/finance-contexts.json --output bench-results/finance-updates.json
```

Repeat with the three other domain exports. The output is consumable by
`examples.groupmem_judge --arm update_trails`. The paired replay additionally
enforces the control's DeepSeek evidence token count on each question.

On December 4, 2026, a paired replay tested all 107 knowledge-update
questions with Bailian's `deepseek-v4-flash-0731` answering and judging.
The first batch sampled ten questions per domain with seed 120604. A second
batch covered the remaining questions with the same frozen retrieval rule.
The two arms share the upstream prompts and the per-question evidence
token cap. Cases with identical evidence reuse the same answer and verdict.

| Questions | Original message and thread retrieval | With decision update evidence |
| --- | ---: | ---: |
| First 40 | 13 / 40 | 16 / 40 |
| Remaining 67 | 27 / 67 | 31 / 67 |
| All knowledge updates | 40 / 107 (37.4%) | 47 / 107 (43.9%) |

Eleven questions went from incorrect to correct and four went from correct
to incorrect (exact two-sided McNemar p = 0.118). The earlier standalone
DeepSeek replay answered 46 of these questions correctly. The paired runs
for knowledge updates cost at most CNY 2.44 before cache discounts.

A follow-up scored the 59 questions in the other categories whose evidence
the text router changed. In those pairs, the control answered 32 correctly
and the modified retrieval answered 36 correctly. The combined replay covers
all 157 questions with changed evidence plus nine unchanged knowledge-update
questions. It moved from 72/166 to 83/166, with 17 rescues and six regressions.
The combined cost was at most CNY 4.03 before cache discounts. These pairs
measure the routed changes. A fresh 715-question end-to-end result is still
needed to report accuracy for this arm.

### Cross-discussion evidence and source windows

`examples.groupmem_bridges` starts with Team's message-and-thread passage
export. It searches question facets, reply links, and rare terms shared
across discussions. It exports up to 24 source quotes per question. Each
quote carries its source channel, timestamp, author, and message ID. The
deterministic arm adds up to three quotes. The model selection arm shows
Flash a pool capped at 6,200 candidate tokens and asks for up to four source
IDs. The reader receives the original quotes resolved from that exact pool.
The original top three passages are reserved and both readers use each
question's original evidence-token cap. Cases with identical evidence reuse
the same answer and verdict. Model selection costs one additional call.

```sh
python3 -m examples.groupmem_bridges --dataset-dir groupmem-source \
  --baseline bench-results/finance-contexts.json --output bench-results/finance-bridges.json
```

Use `selector_request` to construct the model input and keep the candidates
actually sent. Resolve the reply with `parse_selection` and `selected_quotes`,
then apply `pack` from `examples.groupmem_updates` and `fit_evidence` before
answering. The deterministic export is accepted by `groupmem_judge --arm
bridge_quotes` and uses the original byte limit. The paid comparison also
enforced the token limit after packing.

On December 4, the paired replay scored all 182 multi-hop questions with
`deepseek-v4-flash-0731` answering and judging. The first 64 used 16 randomly
selected questions per domain (seed 120605). The remaining 118 reused the
same retrieval and selection rules. Six pairs interrupted by quota errors
completed after retrying at lower concurrency.

| Questions | Original retrieval | Deterministic quotes | Flash source selection |
| --- | ---: | ---: | ---: |
| First 64 | 31 / 64 | 28 / 64 | 37 / 64 |
| Remaining 118 | 60 / 118 | 61 / 118 | 69 / 118 |
| All multi-hop | 91 / 182 (50.0%) | 89 / 182 (48.9%) | 106 / 182 (58.2%) |

Flash selection rescued 24 questions and regressed nine against the original
retrieval (two-sided exact McNemar p = 0.014 across both batches, p = 0.064 for
the 118-question follow-up). Finance moved from 32/48 to 28/48. The other
three domains each gained, with the largest increase in Manufacturing
(19/45 to 28/45). Mean reader evidence fell from 3,205 to 3,133 tokens.
The selector still reads its additional candidates in a separate call. The
experimental cost was at most CNY 8.72 before cache discounts.

`examples.groupmem_drilldown` can instead append source windows. It keeps
all initial evidence. The short policy takes chronological neighbors and
reply quotes around lexical anchors, within a total budget of 12,000
evidence tokens. The wide policy ranks pairs of channels and days, then
retrieves longer slices within a 42,000-token budget. Both keep source
identifiers when adding passages. The optional adaptive planner can propose
up to three further keyword searches within the same transcript. It reads
the question and the first four initial passages. The policies use question
text and source messages. Question types are used only for sampling.

```sh
python3 -m examples.groupmem_drilldown --dataset-dir groupmem-source \
  --baseline bench-results/finance-contexts.json --mode window \
  --tokenizer /path/to/deepseek_v4_tokenizer.zip --output bench-results/finance-windows.json
```

Use the `source_windows` arm with `groupmem_judge --top-k 28`. For the wide
policy use `--mode segment`, then `source_segments` and `--top-k 34`.
The export uses the official DeepSeek tokenizer ZIP or its extracted JSON.
Select `--provider dashscope` for the Beijing Model Studio endpoint and set
`--agent-model deepseek-v4-flash-0731 --judge-model deepseek-v4-flash-0731`
to use the same model in both roles. The client reads the key from the
`OPENAI_API_KEY` environment variable.

On December 4, a balanced 48-question pilot drew two questions per domain
and type, disjoint from the first 64-question bridge sample. With
`deepseek-v4-flash-0731` answering and judging, the original retrieval scored
24/48, short windows scored 29/48 (six rescues and one regression), and
adaptive windows scored 28/48. Adaptive versus short produced two rescues and
three regressions. The reader averaged 3,245, 10,499, and 10,945 evidence
tokens, respectively. All three arms cost at most CNY 3.24 before cache
discounts. This balanced pilot measures retrieval changes on the selected
questions. The repository's full 715-question benchmark is weighted by its
original mix of question types.

The next comparison drew up to four questions per domain and type after
excluding both earlier pilots, yielding 90 questions. All pairs completed,
including nine recovered after the provider returned `insufficient_quota`.
The original retrieval scored 52/90, short windows scored 53/90, and wide
channel-day slices scored 56/90. Wide versus original produced nine rescues
and five regressions (two-sided exact McNemar p = 0.424). Wide slices gained
four of the 16 knowledge-update questions and lost two of the 16 abstention
questions. Mean evidence tokens were 3,124 for original recall, 10,911 for
short windows, and 40,847 for wide slices. The upper cost was CNY 10.58
before cache discounts. These measurements support keeping both expansions
as explicit benchmark arms.

An offline probe checked short verbatim answer strings on 86 historical
multi-hop failures. The original evidence contained ten. Its union with the
bridge pool contained 21. The original evidence plus wide channel-day
slices at approximately 42,000 tokens contained 25, including no extra exact
matches on Technology. References were used only for this post-retrieval
lookup. The count measures literal coverage, including incidental matches,
and provides no answer-accuracy result.

### Full paired DeepSeek replay

The December 4–5 replay froze main at `ef401be` and ran all 715 public
questions. The control reused the original message-and-thread evidence export.
The experimental policy combined question-routed decision trails with Flash
selection of up to four bridge quotes. The reader retained the initial
top three passages. Each experimental context used at most the corresponding
control's evidence-token count. Both arms used `deepseek-v4-flash-0731` for
answering and judging. The experimental policy incurred a separate source
selection call. Identical answer inputs reused one response and verdict.

| Question type | Original retrieval | Decision trails and Flash selection |
| --- | ---: | ---: |
| Temporal | 97 / 162 | 112 / 162 |
| Multi-hop | 87 / 182 | 95 / 182 |
| User implicit | 27 / 49 | 29 / 49 |
| Term ambiguity | 46 / 106 | 46 / 106 |
| Knowledge update | 47 / 107 | 43 / 107 |
| Abstention | 73 / 109 | 69 / 109 |
| All | 377 / 715 (52.73%) | 394 / 715 (55.10%) |

The paired experiment recovered 68 correct answers and regressed 51
(two-sided exact McNemar p = 0.142). A separate audit reconstructed all
715 evidence sets, checked their token caps, and reran the pinned upstream
verdict parser. The upper cost was CNY 24.14 before cache discounts. The
historical 380/715 original score was a separate run. The paired 377/715
count is the direct control for the enhanced policy above.

### Bounded source investigation

`examples.groupmem_investigator.investigate` accepts an already scoped source
index and an existing Team passage list. Flash proposes up to three keyword
searches. A search can use a visible source ID to read the same discussion,
optionally before or after the anchor. It can also search across discussions
within that index. A second selection checks the results and passes through
original messages with source IDs. The method can append quotes under a
reader cap or pack them under the original cap. These experiments use the
pinned public transcript as the bounded index.

A pilot of 116 questions selected up to five per domain and question type
with seed 120609. The original and enhanced answers and judgments come from
the frozen full paired replay. The first investigator scored 65/116 when
packing evidence within the original budget and 71/116 when retaining the
original context and adding selected quotes within 6,500 tokens. Initially,
the validator rejected many plans because the proposed anchors appeared in
the original passage headers instead of the candidate pool. The updated
validator accepts those visible IDs and retains supported instructions in a
partially invalid plan. It discards any action that calls for an unseen anchor.
The second run reused the same Flash plans.

| Policy | Correct | Questions with follow-up searches |
| --- | ---: | ---: |
| Original retrieval | 65/116 | — |
| Decision trails and Flash selection | 66/116 | — |
| Investigator, original reader cap after validation fix | 63/116 | 95 |
| Investigator, preserve original sources and append after validation fix | 71/116 | 95 |

The corrected validator increased follow-up coverage from 55 to 95. The
preserve-and-append variant rescued eight and regressed two against original
retrieval (two-sided exact McNemar p = 0.109). Its final reader averaged 3,635
evidence tokens, compared with 3,244 for the original. A separate source
review of proposed answer replacements kept one rescue and prevented both
regressions, scoring 66/116. The first run, corrected replay, and review cost
at most CNY 7.08 altogether before cache discounts.

Directional lookups score only the messages in the selected neighborhood
using the same BM25 weights. In a CPU-only replay over 2,145 directional
lookups (before, near, and after for the 715 public questions), every ordered
result matched the full-posting-list implementation. Median lookup time
went from 1.371 ms to 0.046 ms on the development machine.

### Episode evidence compression

`examples.groupmem_episode_evidence.collect_episode_evidence` batches the
channel-day source rows into at most six groups of up to 7,200 tokens. Flash
selects source IDs within each batch. A second selection weighs those original
quotes together, and keeps up to eight under a 6,500-token reader cap. The
initial Team passages remain in the reader's evidence. Each model stage only
selects among the source IDs it received.

On the same 90 questions used to compare wide slices, original Team retrieval
scored 52/90, the direct wide-slice reader scored 56/90, and the batch
selection followed by a compact reader scored 57/90. It rescued ten and
regressed five against original retrieval (exact paired p = 0.302). Term
ambiguity moved from 6/16 to 10/16. The selection stages read an average of
34,441 tokens per question in its source excerpts. The final reader
averaged 3,631 evidence tokens, compared with 40,847 for direct wide slices.
The resumed episode experiment completed all 90 and cost at most CNY 15.09
before cache discounts.

### Deeper Team semantic candidates

`examples.groupmem_dense_replay` reads the cached query vectors and current
published source vectors from the benchmark room. It searches the fixture
database read-only and excludes withdrawn evidence. It exports up to 24
additional candidates from the top 40 semantic matches per question. A Flash
source selection may append up to four of these original passages to the
existing evidence, under the same 6,500-token reader cap as the investigator.

```sh
python3 -m examples.groupmem_dense_replay --dataset-dir groupmem-source \
  --baseline bench-results/manufacturing-contexts.json \
  --fixture-db bench-state/manufacturing/authority/memory.db \
  --output bench-results/manufacturing-dense-candidates.json
```

On 189 historical short-answer failures from the full paired replay, literal
answer strings appeared in the original evidence for 27 questions. The
original evidence plus the top 40 semantic candidates contained 56, and the
complete indexed room contained 138. The lookup excludes abstention and uses
references for analysis after candidate generation. A literal match may be
incidental, so these counts measure potential evidence coverage.

A first paid replay used the 116-question investigator sample. Flash selected
additional Team passages and served as answer model and judge. Original
retrieval scored 65/116, the investigator with retained evidence scored
71/116, and the deeper semantic candidate arm scored 72/116. It rescued ten
and regressed three against the original (exact paired p = 0.092). The mean
reader used 3,703 evidence tokens. This candidate arm cost at most CNY 4.75
before cache discounts, with both control results reused.

A separate confirmation selected up to four remaining questions per domain
and type with seed 120612. It covered 86 questions disjoint from the pilot.
The original and deeper semantic arms both scored 48/86, with three rescues
and three regressions. Across the two batches the counts were 113/202 and
120/202, respectively (exact paired p = 0.167). Total cost was at most CNY
8.22 before cache discounts. The confirmation supports retaining semantic
depth as an explicit experiment. The paid candidate lists were reproduced
by the read-only exporter for all 715 questions.

### Native archive search in the Flash reader

`examples.groupmem_archive_agent.research` exposes two read-only tools over a
source index that the caller has already scoped. `archive_search` supports
short terms, exact phrases, channel and author filters, date intervals, and
recent matching messages. `archive_read` returns nearby messages and direct
replies around a source ID already visible to that run. The transcript and
initial passages are untrusted data. Searches receive question text and
source messages. The trial uses the public benchmark fixture as its archive.

The Flash agent can make successive native tool calls after reading each
result. It returns its answer and previously shown source IDs. Each run has
at most seven tool-enabled model turns, 12 lookups, and 22,000 returned
source tokens. A transport passes the provider's assistant messages through
the next turn so reasoning and tool-call IDs are preserved. The final answer
can also be replayed by the regular reader using the original passages plus
the cited source quotes under an 8,000-token evidence cap.

The first real-model comparison froze 48 questions with eight per question
type (seed 120613). It excluded the two deeper semantic samples and the
episode sample. Four incomplete terminal outputs recovered after a retry
explicitly requested JSON without a further tool call. The full-replay
control outputs and their accepted verdicts were reused. The two native
arms share the same question prompt, reader, and upstream judge. Only one
offers archive tools. The follow-up (seed 120614) used another 48 questions
with eight per type, excluding the first native sample and both deeper
semantic samples.

| Policy | First sample | Follow-up | Total |
| --- | ---: | ---: | ---: |
| Original Team retrieval and official reader | 23/48 | 22/48 | 45/96 |
| Decision trails and bridge quote selection | 23/48 | 20/48 | 43/96 |
| Native Flash prompt, initial Team context | 25/48 | 25/48 | 50/96 |
| Native Flash prompt and archive tools | 29/48 | 25/48 | 54/96 |
| Official reader with the tool agent's original citations | 29/48 | 25/48 | 54/96 |
| Archive tools with an answerability check | 31/48 | 26/48 | 57/96 |

The native archive arm rescued 11 and regressed seven relative to its
tool-free control (exact paired p = 0.481). The two batches used 524 lookups
and returned an average of 6,561 source tokens per question. Temporal
accuracy moved from 12/16 to 16/16 against the original reader. Direct
archive answers on abstention moved from 9/16 to 6/16. The tool-free
comparison isolates the added archive access from the changed answer prompt.

The answerability check runs only when the tool-enabled and tool-free
readers disagree on whether the conversation provides an answer. It keeps a
concrete answer when Flash can cite a visible source supporting the requested
fact and keeps the existing expression of uncertainty when support fails.
Cases without a disagreement retain the tool agent's answer. Seven cases
needed the check, which recovered four and regressed one. The combined
answerability policy returned abstention accuracy to 9/16. Comparing it with
the tool-free native arm yielded ten rescues and three regressions (exact
paired p = 0.092). The two batches, preflights, and checks cost at most CNY
18.81 before cache discounts. These are category-balanced pilot results.

### Phase-aware episode indexing

`examples.groupmem_episode_index.EpisodeIndex` builds a source index before
answering questions. Its default groups messages by channel and calendar
day. It can also group by a declared phase and topic when the input supplies
those fields. Retrieval scopes the query before scoring original messages
using topic coverage, reply anchors, first-person authorship, time, and
commitment cues. The index uses original message text, IDs, timestamp,
channel, author, role, and reply links. The declared experiment adds the
public transcript's `phase_name` and `topic` fields. It excludes simulator
decision and state tags and question annotations. T-Mem reports a separate
metadata ablation on its own protocol. [T-Mem metadata analysis](https://arxiv.org/html/2610.12874v1#S5.SS7)

The 72-question pilot (seed 120615) drew 12 per type and excluded both
native archive samples. Each arm kept the original Team passages and used
the same 7,500-token reader cap, or the original evidence count if larger.
The reader and judge were `deepseek-v4-flash-0731`. The two declared arms
used the same added quotes. The masked arm omitted their new phase and
topic headers.

| Policy | Correct |
| --- | ---: |
| Original Team retrieval | 46/72 |
| Prior decision trails and bridge selection | 45/72 |
| Channel and day index | 48/72 |
| Declared phase index, new metadata hidden from the reader | 48/72 |
| Declared phase index, new metadata shown to the reader | 47/72 |

The channel-day arm gained five and lost three against the original,
and the masked declared arm had the same net change. The sample cost at
most CNY 6.78 before cache discounts. These counts show modest, uncertain
accuracy differences on the category-balanced sample.

Across the pinned 715 questions, 262 named a phase present in the original
source metadata. An offline diagnostic checked 189 historical short-answer
failures for literal support. The original evidence contained 27 reference
strings, channel-day expansion contained 41, and declared phase expansion
contained 54. On 90 historical short-answer failures that named a phase,
the original evidence contained 16 reference strings. The complete matching
phase contained 67, and its union with the original evidence contained 68.
References were consulted after retrieval for this literal-match diagnostic.

On another 32 questions explicitly naming a phase (seed 120617), the
original reader scored 18/32 and the prior full-replay enhancement scored
17/32. The short phase arm scored 20/32 with an average of 5,641 evidence
tokens. The complete phase plus the original Team passages scored 19/32
with an average of 44,264 evidence tokens. Both reader arms put the passage
block before the question to permit source-prefix reuse. An additional
selection arm asked Flash to choose exact message IDs from the complete
phase, then gave the regular reader only the original Team evidence and
selected quotes. It scored 18/32 with 3,877 final evidence tokens on average.
The direct and source-selection experiments cost at most CNY 5.62 and
CNY 4.86 respectively before cache discounts.

On 20 short-answer questions eligible for literal matching in this sample,
the complete phase contained the reference string on 11 questions, the short
phase passages on nine, and the model-selected added quotes on four. These
counts audit the source selection after the fact. A focused version kept
only those selected quotes, in timestamp order, with a fallback to the
original evidence on three cases. It scored 14/32, losing six and gaining
two relative to appending the quotes.

`examples.groupmem_episode_reader` can require an exact quote tied to a
passage number for a supported answer. On the same short phase passages,
this answer protocol scored 20/32. It fell back to the regular short
answer on 12 questions without a valid structured response and changed
four verdicts, evenly split between gains and losses. The validator checks
that each quote is present in the indicated passage. The evaluation judge
still checks whether the answer satisfies the question.

A separate diagnostic selected 23 past failures whose true reference
strings appeared in a message in the matching phase, using up to six per
domain (seed 120618). It used the reference to find that original message.
Flash saw the original quotes and the question. The original retrieval had
answered five of these cases correctly. Replay on the selected messages
answered 18/23, while replay with those messages appended to the original
passages answered 16/23. The reference-assisted source selection is a
diagnostic for retrieval and context interference. Its accuracy belongs to
this conditional set of known literals. All episode experiments and the
reference-assisted diagnostic together cost at most CNY 19.57 before cache
discounts.

### Full channel-day replay

The December 5 full replay pinned the clean `35edb6f` snapshot, used its
channel-and-calendar-day source index, and independently answered and judged
all 715 public questions with `deepseek-v4-flash-0731`. It retained the
original Team passages, used a 7,500-token limit except where the original
was longer, and averaged 5,653 evidence tokens. All 15,088 appended messages
were checked against their original source, and the pinned judgment parser
reproduced all reported verdicts. The replay scored 400/715 (55.94%), compared
with 394/715 (55.10%) for the earlier decision-trail policy on the same
questions and model. It rescued 64 and regressed 58 relative to that policy
(exact paired p = 0.651). The model cost was at most CNY 25.72 before cache
discounts.

### Published support and conversation evidence paths

A live hybrid Room context can follow explicit revision dependencies from
ranked anchors to their original supporting records. These records use the
same HeavenBase authorization, current-head, withdrawal, and delivery paths
as direct hits. The Room test exercises the build and refresh HTTP routes,
checks both budgets, excludes a workspace-level dependency from the Room
view, and verifies that a withdrawal removes the support and its
dependent entry on refresh. The receipt retains the prior delivery count.

The public corpus experiment uses original timestamps, reply pointers and
shared references mentioned in the message bodies. It searches multiple
question clauses, follows relevant source links, and reranks original
messages with an optional local MS MARCO cross-encoder. The structured
reader sees the same messages as the flat reader, with linked messages
ordered chronologically and compact relation labels where they fit.
Both variants use the corresponding channel-day context's actual token
count as their ceiling. The source graph never fetches a linked URL.
[T-Mem temporal evidence discovery and linearization](https://arxiv.org/html/2610.12874v1#S4)

The December 5 pilot used seed 120620 and selected 16 questions per type
across four domains. Both new arms used `deepseek-v4-flash-0731` and the
same answer and judge prompts as the 715-question channel-day replay.
The original channel-day judgments were reused.

| Reader evidence | Correct | Mean evidence tokens |
| --- | ---: | ---: |
| Channel-day baseline | 53/96 | 5,429 |
| Reranked sources in retrieval order | 50/96 | 5,373 |
| The same reranked sources ordered by evidence relationships | 52/96 | 5,417 |

The evidence-path context changed for 91 questions, including 73 with a
visible relation label. Compared with the flat arm, it rescued five and
regressed three (exact paired p = 0.727). Compared with channel-day, it
rescued five and regressed six. All 96 questions finished. The model cost
was at most CNY 6.54 before cache discounts.

The offline audit rebuilt both candidate policies on all 715 questions.
Among 193 channel-day failures with a short reference string eligible for
literal comparison, the channel-day context contained 33 reference strings.
The graph context contained 41 and the locally reranked context contained
42, under the same per-question evidence ceiling. The references were used
after retrieval to measure possible evidence coverage.

### Source spans indexed at two granularities

`examples.groupmem_source_spans` keeps exact original message offsets and
indexes short source spans with SQLite FTS5. Each span can be retrieved
independently, while optional semantic anchors point to the complete
message. A span keeps the original author, channel, timestamp, message ID
and character offsets. Room or phase labels, when supplied, are coarse
scoping signals. The declared phase replay reads the original public
`phase_name` field. A dated or ownership question can keep an adjacent
sentence from the same message when it contains the required cue.

The sparse experiment rebuilt all 715 contexts. Each question used the
actual token count from the December 5 channel-day replay as its ceiling
and kept the first three Team passages. An independent audit verified
30,030 selected excerpts against original message text and offsets.
Among the 193 channel-day failures eligible for literal reference
matching, the channel-day passages covered 33, the previous evidence-path
reranker covered 42, and sparse spans covered 44. These are literal
coverage counts.

A separate fixed-seed cohort (120621) uses 20 questions per type across
all four domains. Its questions are disjoint from the preceding 96-case
evidence-path trial. Flash proposed at most four search queries per
case using just the question and asker. The queries are retrieval inputs.
The reader receives verbatim excerpts with provenance. The experiment
verified all 5,040 planned excerpts. Among the 32 pilot cases that both
failed the channel-day reader and were eligible for literal matching, the
new planned contexts covered 13 and channel-day covered seven.

All 120 questions were judged using the same prompts and
`deepseek-v4-flash-0731` as the original channel-day replay.

| Evidence policy | Correct | Mean evidence tokens |
| --- | ---: | ---: |
| Channel-day | 64/120 | 5,522 |
| Sparse source spans | 68/120 | 5,404 |
| Source spans with question plans and declared phase scope | 69/120 | 5,412 |

The planned policy rescued 18 and regressed 13 against channel-day
(exact paired p = 0.473). On 20 knowledge-update cases it scored 5/20,
compared with 10/20 for channel-day. This experiment cost at most
CNY 8.36 including the search plans.

A local BGE-small-en-v1.5 embedding pass indexed all 120,000 public
messages before seeing any question. It supplies whole-message semantic
anchors to the sparse span selector. In all 715 rebuilt contexts, hybrid
source spans covered 48 of the 193 eligible historical misses. Sparse
spans covered 44 under the same per-case evidence cap.
[BAAI model card](https://huggingface.co/BAAI/bge-small-en-v1.5)

The confirmation set used seed 120622, excluded the preceding 120- and
96-question pilots, and covered 93 questions across all four domains.
Five types have 16 cases each, with 13 remaining user-implicit cases.
The answer and judge used the same pinned Flash model and prompts.

| Evidence policy | Correct | Mean evidence tokens |
| --- | ---: | ---: |
| Channel-day | 55/93 | 5,630 |
| Sparse source spans | 56/93 | 5,524 |
| Sparse source spans with local semantic anchors | 61/93 | 5,522 |
| Source spans with question plans and declared phase scope | 59/93 | 5,540 |

The semantic arm rescued 12 and regressed six against channel-day (exact
paired p = 0.238). Retaining channel-day evidence for questions matching
the existing state-update intent rule gave 58/93 with the sparse arm,
58/93 with the semantic arm, and 59/93 with the planned arm. All paired
confirmation runs and the additional plans cost at most CNY 9.05.
A local CPU check over 30 Finance queries measured a 23.87 ms median and
68.16 ms P95 for lexical span search, versus 31.88 ms and 84.10 ms for
channel-day search. These timings cover source selection on 30,000 public
messages with both indexes already built.

### Two-round archive inquiry and quote-gated answer review

The inquiry case starts from a catalog of available channels and declared
phases, with original passages behind Team and source-span hits. The first
lookups accept the channel, phase, author or role, date bounds, and a known
source ID. After seeing the results, Flash can follow a reply or check for
a later decision. Only selected raw passages and their source IDs are
carried into the last stage. A replay with the regular reader retains
its case-specific token ceiling and gives priority to cited originals.

This design applies the documented pattern of returning tool observations
to the next model turn and keeping compact state for later work. Codex's
public Rust source exposes a tool-output retention flag. Claude Code's
documentation describes iterative tool use, verification, and reloading
selected files after compaction. Its public Python Agent SDK also exposes
the CLI subprocess transport.
[Codex agent loop](https://openai.com/index/unrolling-the-codex-agent-loop/)
[Codex retained tool outputs](https://github.com/openai/codex/blob/3ce8141ab3590a1afb0e5845e2e1e90647f36910/codex-rs/core/src/compact_retained_tool_outputs.rs)
[Claude Code agent loop](https://code.claude.com/docs/en/how-claude-code-works#the-agentic-loop)
[Claude Code context compaction](https://code.claude.com/docs/en/context-window)
[Claude Agent SDK subprocess transport](https://github.com/anthropics/claude-agent-sdk-python/blob/6a1d71ee3c28fb5d01bd4a8fe5e6fdcf41ba4981/src/claude_agent_sdk/_internal/transport/subprocess_cli.py)

EvoGroup's public GroupMemBench comparison reports 76.51% for Codex
and 66.98% for Claude Code with DeepSeek-V4-Flash. Codex used an average
of 27.59 tool calls in that protocol. The paired project replay below
uses the pinned 715-question local release as its sampling frame and a
common answer model and judge.
[EvoGroup, Table 4 and Appendix A.1](https://arxiv.org/html/2611.03868v1#A1)

The published Codex CLI core uses Apache 2.0 and includes its two-phase
memory writer. The first phase extracts records from individual threads.
The second phase consolidates the selected records from parallel jobs.
The Claude Code repository publishes plugins, examples, scripts, and the
source for seven built-in hook modules under Anthropic's commercial
terms. The MIT-licensed Python Agent SDK exposes the subprocess transport
for the separately distributed CLI. Claude Code's memory documentation
describes a compact index loaded at session start and topic files opened
as needed. On December 6, 2026, the EvoGroup repository contained a
README, MIT license, and `.gitignore`, with zero GitHub releases.
[Codex CLI license](https://github.com/openai/codex/blob/main/LICENSE)
[Codex per-thread extraction](https://github.com/openai/codex/blob/dac6ca8ac33ffd40be31617eaaf991f7ff105a38/codex-rs/memories/write/src/phase1.rs)
[Codex consolidation](https://github.com/openai/codex/blob/dac6ca8ac33ffd40be31617eaaf991f7ff105a38/codex-rs/memories/write/src/phase2.rs)
[Claude Code repository terms](https://github.com/anthropics/claude-code/blob/main/LICENSE.md)
[Built-in Claude Code hook modules](https://raw.githubusercontent.com/anthropics/claude-code/main/mods/README.md)
[Claude Agent SDK Python license](https://github.com/anthropics/claude-agent-sdk-python/blob/main/LICENSE)
[Claude Code memory](https://code.claude.com/docs/en/memory#how-it-works)
[EvoGroup repository](https://github.com/BigggFatttRabittt/EvoGroup)

Seed 120624 selected 16 questions per type across the four domains and
excluded the two latest source-span samples. All 96 questions completed.
The final reader used `deepseek-v4-flash-0731` with the matching channel-day
evidence ceiling. The direct inquiry used its own answer format, and all
answer variants used the same judgment prompt and model.

| Policy | Correct |
| --- | ---: |
| Channel-day | 59/96 |
| Direct inquiry answer | 53/96 |
| Regular reader with cited originals | 61/96 |
| Quote-gated review of the candidate answers | 60/96 |

The cited reader rescued 11 and regressed nine (exact paired p = 0.824).
It used 5,495 evidence tokens on average against 5,534 for channel-day.
The two rounds performed 5.22 lookups and exposed 5,423 source tokens
per question on average. The audit checked 303 new passages against
original source messages. The review anonymized the candidate answers
and kept the channel-day answer when an alternative did not supply a
verbatim excerpt from displayed evidence. It checked 80 disagreements
and made 41 verified overrides with 87 verbatim excerpts. The full
pilot cost at most CNY 14.60 before cache discounts.

### Continuous conversation windows and verified quote carry

This experiment groups original messages by channel and declared phase,
or by channel and calendar day when a phase is absent. It builds
overlapping windows of up to 3,700 estimated tokens. The ranker combines
message-level keyword hits, sections already found by Team, hybrid
source spans, and original reply links. Explicitly named phases take
priority. Questions about current decisions can reserve a slot for a
later relevant window. The ranker selects up to three windows, ordered
by their first message, with repeated sources removed.

Two policies use the same selected windows. The continuous reader adds
the raw windows to the first two channel-day passages and has a
14,400-evidence-token ceiling. The quote ledger separately reads each
selected window. It carries original excerpts with their source ID,
speaker, date, and a provisional evidence kind such as proposed or
confirmed. A local check requires the excerpt to occur verbatim in its
source message. The regular reader receives the canonical original
messages, with the first three control passages protected and the
question's original channel-day evidence cap enforced. This adapts the
selective retention pattern in the public Codex source and Claude Code
documentation cited above. The module is an optional benchmark policy.

All 715 questions received retrieval decks before scoring. Among 193
previous errors with short, searchable reference phrases, the phrases
appeared in 33 channel-day contexts, 30 continuous-window contexts,
and 48 hybrid-span contexts. The comparison diagnoses literal coverage
and excludes abstentions and questions that already contain the phrase.

Seed 120626 selected 72 questions outside the two-round inquiry pilot,
with 12 questions per type across the four domains. The
control reuses the paired channel-day verdicts. Both new answer variants
used the same answer and judging prompts and `deepseek-v4-flash-0731`.

| Question type | Channel-day | Continuous windows | Verified quote ledger |
| --- | ---: | ---: | ---: |
| Temporal | 9/12 | 5/12 | 9/12 |
| Multi-hop | 6/12 | 7/12 | 8/12 |
| User implicit | 6/12 | 7/12 | 7/12 |
| Term ambiguity | 2/12 | 5/12 | 4/12 |
| Knowledge update | 7/12 | 6/12 | 7/12 |
| Abstention | 7/12 | 6/12 | 7/12 |
| All | 37/72 (51.39%) | 36/72 (50.00%) | 42/72 (58.33%) |
| Mean evidence tokens at the final reader | 5,454 | 11,260 | 5,415 |

The ledger rescued six and regressed one against channel-day (two-sided
exact paired p = 0.125). The separate quote selection stage performed
216 additional window reads across the 72 cases. Continuous windows
rescued nine and regressed ten against channel-day. Across all three
variants, 47 of 72 questions had at least one correct answer, based
on retrospective use of the reference judgments. An independent audit
reconstructed all 715 decks, verified 346 retained excerpts against
the archive, and reproduced all 142 new verdicts with the pinned parser.
Both new policies remain opt-in. The full 715-question score remains
the channel-day result above. The pilot cost at most CNY 4.77 before
cache discounts.

### Wide source previews with selective original reads

A failure review started from the 25 questions missed by all three
conversation-window arms. The answers often used a plausible but
different deadline, speaker, or decision version. Four missed questions
required abstaining. Among the 14 misses eligible for literal phrase
matching, 12 references appeared somewhere in their domain archive.
Four appeared in the channel-day contexts, five in the continuous
contexts, and four in the quote-ledger contexts.

The optional preview index interleaves candidates from named phases,
the asking user or named role, whole-archive lexical hits, hybrid source
hits, and source-linked neighbors. A result is a single original excerpt
with a message ID, offset, date, speaker, channel, and phase. The reader
can browse the list before deciding which messages to open. It can also
open up to two direct reply neighbors per request. The opening step
checks each requested ID against the advertised list. This uses the
same search-then-read pattern as source browsing in coding harnesses.
EvoGroup describes separate grep and file-reading tools for the group
agent, and progressive disclosure for its trajectory analysis.
[EvoGroup, Sections 2.1 and 2.3](https://arxiv.org/html/2611.03868v1#S2)

Generating previews for all 715 questions took no API calls. The
candidate list averaged 100.1 previews and 6,274 tokens. In 193 earlier
errors eligible for literal phrase matching, 33 references appeared in
channel-day passages, 48 in hybrid spans, 51 in preview excerpts,
and 64 in the complete messages behind the previews. Of the 14
eligible errors missed by all three conversation-window arms, seven
references appeared in the previews and ten in their full messages.
These counts measure literal availability of a short reference phrase.

Seed 120627 selected 72 cases outside the archive-inquiry and
conversation-window pilots, with 12 questions per type from four
domains. All arms use the pinned `deepseek-v4-flash-0731` reader and
judge. Both new final contexts protect the same first three control
passages and obey the control's per-question evidence budget. The first
preview policy packs ranked excerpts directly. The original-read policy
adds one model call that chooses IDs from the wide preview list. The
final reader sees the chosen canonical full messages and the metadata
of the originating phase.

| Question type | Channel-day | Ranked previews | Selective original reads |
| --- | ---: | ---: | ---: |
| Temporal | 9/12 | 12/12 | 12/12 |
| Multi-hop | 8/12 | 9/12 | 9/12 |
| User implicit | 7/12 | 7/12 | 9/12 |
| Term ambiguity | 4/12 | 7/12 | 6/12 |
| Knowledge update | 7/12 | 8/12 | 8/12 |
| Abstention | 10/12 | 8/12 | 9/12 |
| All | 45/72 (62.50%) | 51/72 (70.83%) | 53/72 (73.61%) |
| Mean evidence tokens at the final reader | 5,612 | 5,592 | 5,575 |

Selective reads rescued 13 and regressed five against channel-day
(two-sided exact paired p = 0.096). They rescued six and regressed four
against ranked previews (p = 0.754). The selector saw 100.3 previews
and chose 10.3 full messages and replies per case on average. At
least one of the three arms was correct on 60/72 in a retrospective
check using reference judgments. An independent audit verified 71,574
preview offsets and 743 opened originals or reply neighbors, and
reproduced all 141 new judgments. Both new policies remain optional
benchmark experiments. The full replay remains the 400/715
channel-day result above. The pilot cost at most CNY 2.78 before
cache discounts.

### Full selective-original-read replay

The replay pinned QuoteMem-team at `812b83c` and completed the
715 public questions from GroupMemBench commit `461f00c`. It froze the
same preview decks, selector, reader, judge, and per-question evidence
limits as the 72-question pilot. It reused those 72 selective-read
verdicts and evaluated the remaining 643 questions. It compared all
results with the frozen channel-day replay on the same cases.

| Question type | Channel-day | Selective original reads |
| --- | ---: | ---: |
| Temporal | 104/162 | 131/162 |
| Multi-hop | 99/182 | 125/182 |
| User implicit | 31/49 | 37/49 |
| Term ambiguity | 44/106 | 57/106 |
| Knowledge update | 52/107 | 57/107 |
| Abstention | 70/109 | 63/109 |
| All | 400/715 (55.94%) | 470/715 (65.73%) |
| New 643 questions only | 355/643 (55.21%) | 417/643 (64.85%) |

Selective reads rescued 115 questions and regressed 45 (two-sided
exact paired p = 2.98e-8). Final reader evidence averaged 5,619
tokens, compared with 5,653 for channel-day. The selector incurred one
additional Flash call and viewed 6,274 preview tokens per question on
average. It opened 10.0 original messages or reply neighbors per
question. Five initially throttled questions completed with a
lower-concurrency retry. The 643 new evaluations cost at most
CNY 16.71 before cache discounts.

An independent audit rebuilt the evidence for all 715 questions,
checked 71,574 preview offsets and 7,184 opened sources, reproduced
686 verdicts from the recorded outputs, and checked 29 unchanged
contexts against the channel-day results. Across the 193 old misses
eligible for literal matching, the reference phrase appeared in 59
final selective-read contexts, up from 33 channel-day contexts.

The largest gains were on temporal and multi-hop questions. Abstention
regressed by seven questions. The final accuracy was 102 correct
answers short of the 572/715 needed for 80%. The benchmark runs over
the pinned archive, with the raw source selection performed by the
QuoteMem-team benchmark module.

An offline check of the saved answers led to a broader detector for
explicit statements of insufficient source evidence. It identifies
63 answerability disagreements, compared with one for the earlier
pattern. The flagged cases include all 12 abstention regressions and
29 improvements across question types. The detector is a signal for
evidence review. This check used the frozen results retrospectively.

### Conditional source verification and requirement-specific search

The quote review runs when one of the two archived readers explicitly
reports insufficient evidence and the other proposes a concrete answer.
Both original evidence lists are interleaved under the channel-day
reader's per-case budget. Flash receives only the concrete candidate
and the sources. Accepting the candidate requires a visible,
verbatim excerpt. The fallback uses the archived answer that reports
insufficient evidence. This adapts conditional evidence criticism to
the fixed Flash reader.
[Self-RAG](https://arxiv.org/abs/2310.11511)

The rule triggered on 63 of the 715 questions, and all 63 checks
completed using `deepseek-v4-flash-0731`. The review accepted 25
concrete answers with 44 verified excerpts. Applying the decisions to
the frozen answer verdicts rescued five cases and regressed nineteen,
changing the total from 470/715 to 456/715. Abstention increased from
63/109 to 65/109. The review cost at most CNY 0.53 before cache
discounts.

The requirement-specific search asks Flash which facts in the current
draft lack original support. It can plan up to three separate evidence
needs and two searches per need. It then selects exact excerpts only
from the sources returned for that need. The final reader keeps its
first three passages and the original per-question token limit. It
gets the canonical messages behind verified excerpts. The routing
runs on the question, current passages, and draft answer.
[IRCoT](https://aclanthology.org/2023.acl-long.557/)

Seed 120629 selected 96 questions, with 16 per type and with the
prior preview pilot and quote-review cases excluded. Both arms used
`deepseek-v4-flash-0731` for answering and judging.

| Question type | Selective original reads | Search by evidence requirement |
| --- | ---: | ---: |
| Temporal | 15/16 | 15/16 |
| Multi-hop | 14/16 | 13/16 |
| User implicit | 14/16 | 10/16 |
| Term ambiguity | 8/16 | 10/16 |
| Knowledge update | 8/16 | 10/16 |
| Abstention | 10/16 | 11/16 |
| All | 69/96 | 69/96 |

The search changed the final evidence on 86 cases, rescued eight, and
regressed eight. Final evidence averaged 5,432 tokens versus 5,437
for selective reads. The audit verified 162 original excerpts and
reproduced all 86 new judgments. The search and reader calls cost at
most CNY 2.49 before cache discounts. Both variants remain optional
benchmarks. The best full benchmark result comes from the
selective-original-read policy.

An offline source audit examined 130 remaining errors with
short, searchable reference phrases. The phrases appeared in 102
original archives, 75 of the top three retrieved phase scopes, 44
of the preview candidate sets, and 37 final reader contexts.
For term ambiguity, the top three phase scopes covered 30 of 34
such errors, while the previews covered 11. The reference phrases
were consulted after retrieval to measure literal availability.

### Complete named-phase context pilot

A separate larger-context trial routed by explicit phase names in
the question. Out of 262 cases with an explicit scope, 111 could
fit all messages from the selected named episodes under a 48,000
evidence-token limit. A seed-fixed sample of 56 cases excluded the
preceding pilots. It retained the first three selective-read
passages and added the original messages in chronological order.
Both arms used the same `deepseek-v4-flash-0731` answer and judge
protocol.

| Policy | Correct | Mean evidence tokens |
| --- | ---: | ---: |
| Selective original reads | 41/56 | 5,293 |
| Complete episodes from the explicitly named phase | 37/56 | 33,429 |

Complete episodes rescued three and regressed seven
(exact paired p = 0.344). The audit checked 18,900 original
message occurrences and reproduced all 56 judgments. This pilot
cost at most CNY 3.19 before cache discounts.

A local follow-up searched for additional semantic candidates within
the named phases of all 262 explicitly scoped questions. It used
the existing BGE vectors and the same 6,800-token preview ceiling.
Among 69 remaining errors eligible for short phrase matching, the
complete messages behind the previews covered 33 references, up
from 31. This is an offline recall diagnostic.

### Token-level late interaction for the source previews

The local index encodes the 120,000 original messages with the pinned
INT8 export of `mxbai-edge-colbert-v0-17m`, revision `592c641`.
It stores the individual token vectors for every message, up to 160
model tokens. Each question token matches its most similar message
token, and the mean of those matches ranks the message. Padding is
excluded. The original archive supplies the displayed text and
source offsets.
[Mixedbread model and export](https://huggingface.co/mixedbread-ai/mxbai-edge-colbert-v0-17m/tree/592c6417c1c6687572043408ed1ae5196bce16b1)
[ColBERTv2](https://aclanthology.org/2022.naacl-main.272/)

The paired local rerank gives the same broad candidate pool to
both the single-vector BGE scorer and the token-level scorer.
The pool combines global and scoped retrieval, lexical hits, and
the existing source previews. A separate arm searches the full
30,000-message domain directly with the token-level scorer. Each
result fits the same 6,800-token preview ceiling. The retained
prefix variant keeps the first 64 original previews and uses
both rankers to supplement the tail with novel sources.

All 715 questions were processed locally. The table counts the
130 previous selective-reader errors eligible for literal reference
matching. A full-message hit means the reference phrase occurs in
an original message available to open from a displayed preview.

| Preview policy | Full-message hits |
| --- | ---: |
| Existing selective-read previews | 44/130 |
| BGE ranking of the broad pool | 47/130 |
| Token-level ranking of the same pool | 46/130 |
| Token-level ranking of the complete domain | 45/130 |
| Retain the existing prefix and supplement the tail | 47/130 |

The broad pool contained matching originals for 71 of these errors
before preview selection. The top 260 results of the whole-domain
token scorer contained matching originals for 69. Its median
ranking latency was 80.8 ms per domain query on the development
machine. The local assessment used no model API calls. The
end-to-end selective-read reference remains 470/715.

### Quoted decision transitions at ingestion

The timeline indexes original change clauses along with their
speaker, timestamp, and exact source range. It links a change to an
earlier candidate by reply ancestry within the same conversation
scope, or by shared subject terms within that scope. An earlier
source with different phrasing can therefore lead to a later
change. Proposals stay separate. The index uses original message
text, replies, and declared conversation scope.
[EGMemory](https://arxiv.org/abs/2609.23465)
[T-Mem](https://arxiv.org/abs/2610.12874)

The four domains produced 10,342 change candidates. Of these,
4,561 had a reply-ancestry link, 4,833 had a same-scope lexical
link, and 948 were standalone. The context builder keeps the first
three selective-read passages and the original case-specific
evidence token ceiling. It adds up to three linked groups of exact
source excerpts, ordered earlier before later within each group.

The comparison covers all 107 GroupMemBench knowledge-update
questions with `deepseek-v4-flash-0731` as the reader and judge.
It rescored 99 changed contexts and reused eight identical
contexts. Both policies answered 57/107 correctly. The timeline
rescued ten answers and regressed ten. Mean final evidence length
was 5,733 tokens for the timeline and 5,740 for the control.
The audit rebuilt all 715 candidate contexts, checked the 288
transitions packed for the update questions, and reproduced all 99
new judgments.
The paired replay cost at most CNY 1.52 before cache discounts.

An isolated Team Room exercise passed an earlier and later exact
quote into the existing QuoteMem-backed HeavenBase service. A
proposal left the current head in place. Explicit confirmation made
the later quote current and closed the earlier revision's validity
interval. The earlier decision was visible at its historical
sequence. An out-of-Room reader was denied access, and withdrawing
the later evidence removed it from the current state. These checks
exercise the storage and authorization lifecycle with fixture
messages. GroupMemBench used the benchmark timeline over the pinned
public transcript.

#### Restore the displaced passages

The prior timeline omitted 296 original passages across the 99 questions
where it added a change block. This follow-up used exactly the same
288 linked source blocks at the same position, restored the omitted
passages in their original order, and retained the first three passages.
It covered all 107 knowledge-update questions with the same prompts,
answer model, and judge (`deepseek-v4-flash-0731`). The restored reader
used 295 more evidence tokens on average than the selective original
reader. The largest increase was 537 tokens.

| Policy | Correct |
| --- | ---: |
| Selective original reads | 57/107 |
| Timeline with the original token ceiling | 57/107 |
| Same timeline blocks with the original passages restored | 50/107 |

Against selective reads, the restored policy rescued four and regressed
11 (two-sided exact paired p = 0.118). Against the original timeline
policy, it rescued five and regressed 12 (p = 0.143). Restoring passages
recovered five of the original timeline's ten regressions. Six questions
that both previous versions answered correctly regressed after restoration.
The reader simultaneously received more evidence and different evidence
combinations, so the paired changes do not identify individual causes.
For example, a logistics-continuity question received additional source
blocks about freezing an audit feed and forecasting. The reference answer
concerns carrier cold-chain capacity and backup vendors. The source
blocks belong to the same project but address different work.

The audit reconstructed all 107 contexts, replayed 99 judgments from the
recorded responses, and checked eight unchanged controls. The ledger
settled 199 successful requests. The upper cost was CNY 3.2180 before
cache discounts.

#### Explicit references between discussions

In the 120,000 public messages, 92,778 reply references resolved to
original messages, all within the same channel. Three of 369 distinct domain-local
artifact links appeared in more than one channel. A second index counted
9,976 mentions of another uniquely named discussion in the message body.
Of these, 3,456 followed explicit comparison wording. To suggest a
cross-discussion decision source, the index required a unique topic or
phase, a direct citation, and a committed or revised statement in the same
excerpt. It added zero candidate excerpts over the 715 questions. This
diagnostic used the public archive and original questions only. The
GroupMemBench paper describes cross-project references as part of its
message-generation setup.
[GroupMemBench, cross-project bridge generation](https://arxiv.org/html/2605.14498v2)

### Interactive phase and original-source browsing

The browser gives Flash read-only tools to find a phase, search
previews with source filters, open original messages, follow replies,
and retrieve related decision history. Each tool reads within the
supplied conversation archive. The search and source-opening steps
are separate. The native tool loop allows up to 14 tool-enabled
turns, 30 calls, and 28,000 returned source tokens.
[EvoGroup](https://arxiv.org/html/2611.03868v1#S2.SS1)

A direct-answer arm scores the browser's answer. The same question is
also replayed through the regular reader with the original messages
behind locally verified, verbatim citations. That replay preserves the
first three passages and the original per-question evidence ceiling.
Both variants use the pinned `deepseek-v4-flash-0731` judge.

Seed 120632 selected six domain-mixed questions per question type.
The first six formed the transport preflight and were reused in the
same 36-case simulation. Every browser produced a structured answer.

| Policy | Correct |
| --- | ---: |
| Selective original reads | 24/36 |
| Interactive browser answer | 24/36 |
| Regular reader with the browser's cited originals | 26/36 |

The cited-source reader rescued four and regressed two (two-sided
exact paired p = 0.688). Browsing averaged 6.11 tool calls and
3,533 returned source tokens. Across all questions it produced 79
verified excerpts, changed the final evidence for 35 questions,
and kept final reader evidence at a mean of 5,753 tokens compared
with 5,767 for the control. The audit replayed 220 tool calls and
63 new judgments across the 36 cases. The pilot cost at most CNY 3.06 before
cache discounts. This remains an optional benchmark policy. The
715-question selective-read score remains 470/715.

### Question-independent fact indexing on Healthcare

The pilot extracted source references and search descriptions from all
30,000 original Healthcare messages before loading any questions or
reference answers. The 679 ingestion requests produced 11,258 verified
excerpts from 10,131 distinct messages. Validation rejected 730 proposed
entries. Each accepted excerpt matched a contiguous range in its source.

Lexical and local BGE retrieval used the descriptions and the excerpts.
The fact route replaced part of the candidate preview list with new source
IDs. The selector saw original text and metadata. It opened full messages
through the existing phase-aware reader. Both preview and final evidence
were capped at the corresponding frozen control's actual token count for
each question. The answerer and judge both used
`deepseek-v4-flash-0731` with the frozen prompts.

| Healthcare policy | Correct | Accuracy |
| --- | ---: | ---: |
| Selective original reads | 87/130 | 66.92% |
| Selective original reads with fact-index candidates | 78/130 | 60.00% |

Five questions changed from incorrect to correct, and 14 changed in the
other direction (two-sided exact paired p = 0.064). Four of the five
improved cases opened at least one newly offered source. All 14 regressed
cases omitted at least one source selected by the control. The treatment
opened a newly offered source in 83 cases and averaged 4,158 final evidence
tokens against 4,179 in the control. The audit reconstructed all 130
evidence decks and replayed 123 new judge verdicts. Ingestion cost at most
CNY 6.26 and evaluation CNY 3.10 before cache discounts. The fact route
is confined to this pilot. The best verified full GroupMemBench replay
scored 470/715.

### Append-only recall of missing evidence

Seed 120636 selected 20 questions per type across the four domains.
Independent scans checked three packets of original messages per question.
One packet contained nearby conversation and two contained previously
unopened lexical and semantic hits. The scanner returned source IDs and
contiguous quotes. A second call selected which verified quotes added a
requested detail or resolved a contradiction. The final reader retained
the frozen selective-read context in full and could append at most 820
tokens. When the selector added nothing, the run reused the frozen answer
and verdict. Answering and judging used `deepseek-v4-flash-0731`.

| Policy | Correct |
| --- | ---: |
| Selective original reads | 72/120 |
| Selective original reads with supplemental evidence | 73/120 |

Two questions improved and one regressed (two-sided exact paired p = 1).
The run checked 360 packets containing 13,714 message occurrences and
validated 917 excerpts. Supplemental evidence reached 14 final contexts
and averaged 20.65 extra reader tokens across all 120 questions. The
audit reconstructed every packet, verified that all 120 contexts retained
their original passages in order, and reproduced the 14 new judgments.
A lower-concurrency retry completed the 14 cases initially throttled by
the provider. The pilot cost at most CNY 3.60 before cache discounts.

A separate offline diagnostic covered the 130 previously missed questions
with short searchable reference phrases. The frozen context contained the
phrase in 37 cases. The top three complete episode scopes covered 75,
including 40 with a new phrase hit relative to the frozen context. The
first episode alone covered 66. The diagnostic measures literal presence
in the original archive.

An eight-request transport preflight checked the feasibility of deeper
episode scans. Each request contained one question and the same 6,893-token
source block. With the question first, 0 of 28,421 input tokens came from
the cache. With the source block first, 20,736 of 28,417 did, including the
cold request. The preflight had at most CNY 0.09 of cost before discounts.
A local plan assigned all 715 questions to their first retrieved episode
and partitioned each episode into chronological blocks. It contains
1,009 blocks and 3,139 planned single-question source scans. Source inputs
alone would cost CNY 48.66 off peak with no cache hits, or CNY 18.82 under
ideal reuse of repeated source tokens. These are schedule estimates and
exclude output, selection, and answer costs.
[Model Studio context caching](https://help.aliyun.com/zh/model-studio/context-cache)
[Model Studio model pricing](https://help.aliyun.com/zh/model-studio/model-pricing)

### Complete phase scan with independent question requests

Seed 120640 selected 96 paired questions with 16 per type, excluding the
earlier append-only pilot. The scanner read every original message in the
first retrieved episode. Each request supplied the original source block
before one question, which allowed reuse of identical source prefixes.
The benchmark used `deepseek-v4-flash-0731` for scanning, answering, and
judging. The final reader retained every frozen passage and could append
up to 960 tokens of verified excerpts selected in deterministic order.

| Policy | Correct |
| --- | ---: |
| Selective original reads | 63/96 (65.63%) |
| Complete phase scan with appended excerpts | 55/96 (57.29%) |

One question improved and nine regressed (two-sided exact paired
p = 0.0215). The audit reconstructed 428 source reads and 821 verified
excerpts. It confirmed unchanged baseline passages for all 96 questions,
replayed 71 new judgments and checked 25 reused verdicts. The scanner
processed a mean of 46,504 source tokens per case. The mean increase in
the final reader was 365 tokens. With reported cache discounts and
conservative request accounting, the run cost at most CNY 6.73. Its
equivalent uncached upper cost was CNY 8.27.

Among 15 prior misses eligible for a literal-phrase diagnostic, four had
the reference phrase in the scanned scope and absent from the frozen
reader context. The scanner returned none of these four phrases. In a
separate check of four regressed first-person questions, 17 added sources
were written by someone else and omitted the asker from the excerpt. The
phase-scan prototype remains an isolated benchmark experiment.

An eight-case follow-up repartitioned the same source material into
173 blocks of up to 2,850 tokens. The four prior misses with new literal
matches were selected for diagnosis. The scanner still did not cite
any original message containing those matches. Two of the four matches
were dates for a project-wide target with no link to the deadline asked
about. The follow-up cost at most CNY 1.15 with cache discounts.

Across five archived full DeepSeek-V4-Flash policies, 558 of the 715
questions had a stored answer judged correct by at least one policy. This
retrospective union uses reference verdicts and measures the coverage of
existing answers. Achieving 80% requires 572 correct answers.

### Calendar normalization on already-read sources

The date index binds an explicit date expression to its original task
clause. It resolves relative days from the source timestamp and preserves
the distinction between inclusive and exclusive deadlines. Across the
120,000 original messages it found 34,026 such bindings. In 261 questions
with a unique explicit reference date, the first date candidate matched
in 120 cases, compared with 105 for the original previews. At rank 16,
the date index matched 177 cases and the original previews matched 202.
These counts compare date values after the candidate decks were frozen.

A separate replay preserved every original passage and appended the
normalized dates from visible clauses with matching source IDs and exact
text. It opened no additional messages. Seed 120644 split the 209 cases
with applicable annotations into a 104-case development cohort and a
105-case holdout. Annotations averaged 104 tokens. Answering and judging
used the same original prompts and `deepseek-v4-flash-0731` model.

| Policy | Development | Holdout |
| --- | ---: | ---: |
| Selective original reads | 81/104 | 80/105 |
| Add normalized dates and reread every annotated case | 82/104 |  |
| Reuse the original answer when it already gives a date in the annotations | 86/104 | 80/105 |

The reuse rule was selected on the development cohort. It reread 44
holdout cases and reused 61 original answers. Three holdout questions
improved and three regressed (two-sided exact paired p = 1). A replay
over the 715 stored outcomes gives 475 correct when that rule is applied
to both cohorts. All five additional correct answers came from the
development cohort. The independently evaluated full comparator scored
470/715. The two annotated replays cost a combined CNY 5.26 before cache
discounts.

### Question-first relation alignment

The experimental index assigns relation cues to exact message clauses and
keeps the source author, scope, and reply parent. The query matches the
requested relation and uses an asker constraint for a personal request.
Both local reranks use the same lexical and dense signals. The aligned
route additionally uses the relation cues, asker match, and reply
antecedents. This adapts structured fact alignment to conversation
sources. [FACTA](https://aclanthology.org/2026.findings-aacl.90/)

All 715 questions received original-source decks with at most 1,950
preview tokens. In the 130 old misses eligible for literal comparison,
the first 1,950 tokens of the frozen previews exposed full messages with
the reference phrase in 26 cases. Plain clause search and relation-aligned
search each exposed such messages in 34 cases. The displayed excerpts
themselves included those phrases in 19, 21, and 24 cases respectively.

An end-to-end pilot used 12 questions per type (seed 120648). Flash
planned relations from the question and asking user alone. The runtime
accepted a search anchor only when it appeared in the question. A second
call selected additional original evidence by exact quote. The reader
retained its original context and could add up to 780 evidence tokens.
All calls used `deepseek-v4-flash-0731`. The original reader got 48/72
and the relation-aware variant got 47/72. Nine cases were answered again
with added originals. The run verified 103 relation slots, 2,116 visible
previews, and 28 selected excerpts. The audit reproduced the nine new
judgments and verified all 72 preserved contexts. The run cost at most
CNY 2.14 before cache discounts.

An offline ensemble check counted one alternative answer each from the
channel-day, decision-trail, and Team hybrid retrieval families. Replacing
the selective-reader answer when all three alternatives agreed exactly
changed 13 answers. It rescued two, regressed seven, and scored 465/715.
Allowing near-identical wording gave the same total. These checks used
archived answers and their existing verdicts.

### Per-requirement source proofs with unchanged evidence

An 84-question replay used 14 questions per type (seed 120652) outside the
relation-alignment pilot. On the exact original selective-read passages,
Flash stated the status of each requested fact and tied established facts
to numbered, verbatim evidence. The validator required question anchors
and visible quotes. It reused the original answer if the model failed
validation after a retry. The answer and the original judgment prompt
both used `deepseek-v4-flash-0731`.

| Policy | Correct |
| --- | ---: |
| Selective original reads | 58/84 |
| Per-requirement proofs | 51/84 |

Five questions improved and 12 regressed (two-sided exact paired
p = 0.143). Temporal questions went from 11/14 to 5/14. Several proof
answers declared a date missing even though the original message's
timestamp and relative wording supported calculating it. Abstention
went from 8/14 to 10/14, and user-implicit questions from 11/14 to 13/14.

The audit confirmed identical evidence on all 84 cases, 74 valid
traces, 193 exact citations, and 68 new judgments. Thirty-nine cases
needed a retry. A retrospective rule accepting only fully established
proofs scored 57/84. Both proof-reading runs together cost at most
CNY 6.26 before cache discounts.

### Archive graph diffusion and preview selection

The offline replay used all 715 public questions on the same selective-read
inputs. The graph links validated replies, exact artifact references,
explicit identifiers, and participants within the same episode. It diffuses
existing lexical and semantic search scores through those links and checks
the first 240 results. The preview policy retains the first 64 original
entries and fits the tail within the original per-question token ceiling,
which is at most 6,800 tokens. The graph uses the corpus's posted references
and reads the original messages from the archive.
[HippoRAG 2](https://arxiv.org/abs/2502.14802)

Among the 245 questions the frozen reader got wrong, 130 had a short
reference phrase eligible for exact matching after normalization. The
reference phrase was visible to the reader in 37 cases. The original
full message behind a preview contained it in 10 more cases. In another
55 cases it was available elsewhere in that domain's archive. The remaining
28 had no contiguous match in the archive. A matching phrase can account
for only part of the answer.

| Stage | Questions with a matching phrase out of 130 |
| --- | ---: |
| Full messages behind original previews | 44 |
| Top 240 from direct search seeds | 53 |
| Top 240 after graph diffusion | 58 |
| Full messages behind the compact direct-search deck | 49 |
| Full messages behind the compact graph deck | 43 |

The two top-240 lists together reached 59 cases, including five found
only through graph diffusion after accounting for direct search and the
original previews. Keeping the original preview sources and up to 168
novel sources exposed the matching phrase in 61 cases before applying
the preview budget. Median time for direct ranking and graph diffusion
ranged from 6.9 to 18.1 ms per question across the four domains.

A local MS MARCO MiniLM cross-encoder reordered the same pool of up to
168 novel sources. Both versions alternate new and original results in
the tail of the preview deck. All 715 decks were rebuilt using the same
64-entry prefix and per-question ceiling.

| Preview policy | Matching full sources out of 130 | Matching excerpts out of 130 |
| --- | ---: | ---: |
| Original | 44 | 32 |
| Direct and graph union | 45 | 32 |
| Union with MiniLM | 51 | 36 |

MiniLM admitted a matching original message in eight previously uncovered
cases and lost one original match. Median time per newly reranked case
was 1.62 seconds on the test machine.

A second audit looked at longer reference answers. It matched rare
five-word phrases appearing in at most 12 messages in the domain archive,
excluding phrases repeated from the question. Among 51 old errors outside
the short-phrase audit that were eligible for this check, 38 had an archive
match, 19 had a match in the full messages behind the previews, and 16 had
a match in the reader passages. With MiniLM, 23 had a match behind the
previews, and 13 displayed a matching phrase in an excerpt, up from 11.
Two nonoverlapping phrases matched in the archive for 25 cases and in
the original reader passages for 12. Of 72 eligible questions handled
correctly, 59 had an archive match and 54 had a reader match. Both
diagnostics inspect frozen outputs. Retrieval uses the questions and
archive only.

The independent integrity check rebuilt 2,860 decks and verified 276,887
excerpt offsets, their preserved prefixes, and their token ceilings.
The replay made zero paid API calls. The graph and reranking prototypes
are available in the local benchmark artifacts. The end-to-end
DeepSeek-V4-Flash result remains 470/715.

### Query facet coverage in a fixed preview budget

The local trial retains per-token ColBERT matches for each message. It
uses the scores for the individual phrases in a question to retrieve
additional originals. When a phase is explicit, its label is omitted
from the phrase scores and its messages receive a scope bonus. The
balanced policy reduces the ranking weight of a phrase as more excerpts
matching it are included. The flat policy uses the same candidate pool
without that reduction. Both preserve the original 64-entry prefix and
the per-question preview ceiling of at most 6,800 tokens.
[ColBERT](https://arxiv.org/abs/2004.12832)
[Search result diversification by subqueries](https://doi.org/10.1007/978-3-642-12275-0_11)

| Preview policy | Original sources with a match out of 130 | Excerpts with a match out of 130 | Longer-answer misses with a matching source out of 51 |
| --- | ---: | ---: | ---: |
| Original selector previews | 44 | 32 | 19 |
| Flat facet ranking | 46 | 33 | 21 |
| Balanced facet ranking | 46 | 33 | 19 |
| Previous local MiniLM ranker | 51 | 36 | 23 |

The reference phrases were checked after generating the decks for all
715 public questions. The integrity audit verified 138,583 exact
excerpt offsets across the two new decks per question. Median preparation
latency was 193 ms per question, including full-domain token similarity
and preview packing. A seed-fixed 144-question sample was recorded before
retrieval. Its 27 eligible previous errors included eight full-source
matches with each facet policy and the original previews.

An append-only check retained every passage from the frozen reader and
allowed up to five new exact excerpts and 540 additional tokens per
question. Both facet policies moved short phrase exposure from 37 to 38
cases. Taking additional excerpts from the original shortlist kept that
count at 37. The three alternatives each matched the original reader on
16 of the 51 eligible longer-answer errors. The audit reconstructed
2,145 extended contexts from original source offsets.

### Learned query expansion over original-message postings

A second local route applied the pinned SPLADE++ encoder only to each
question. It kept the original query terms and added up to 28 weighted
terms present in the domain vocabulary. Both arms used the same original
message postings, document length weights, scope rules, and token ceilings.
Each arm alternated its new sources with the prior MiniLM preview tail.
The original 64-entry prefix was preserved.
[SPLADE v2](https://arxiv.org/abs/2109.10086)
[Pinned ONNX model](https://huggingface.co/Qdrant/Splade_PP_en_v1/tree/600ce23fd7611e71694fcf724f46778f1ad24c1c)

| Query terms | Matching full sources in the first 240 results out of 130 | Matching full preview sources out of 130 | Matching excerpts out of 130 |
| --- | ---: | ---: | ---: |
| Original | 54 | 49 | 33 |
| Original plus learned terms | 54 | 49 | 33 |

Each of the two top-240 lists uniquely exposed a matching original in
one case. Both preview versions matched 23 of the 51 eligible
longer-answer errors. The independent audit verified 138,267 original
excerpt offsets across both variants on all 715 questions. The facet and
query-expansion trials cost CNY 0. The prototypes are preserved in the
local benchmark artifacts. The full answer score remains 470/715.

### Group the same excerpts by original discussion

The formatter resolves the existing message and thread headers against
the pinned archive. It groups the quotes by their original channel,
phase, and topic. Within a group, it lists the messages chronologically,
shows explicit reply links when the parent is also visible, and lists
repeated speaker roles once. The order of the groups follows the rank of
their first retrieved passage. Every original quote occurrence is kept.
A partial fallback preserves exported thread windows verbatim when fully
grouping them would exceed the original per-question token limit. A full
fallback reuses the original context if the partial version exceeds it.
[T-Mem's evidence organization experiment](https://arxiv.org/html/2610.12874v1#S5.SS4)

The audit checked the text and provenance of all 40,861 original message
occurrences across 715 questions. It grouped all records on 575 questions
and retained some original thread-window blocks on 139. One question kept
its original layout. The average context shrank from 5,619 to 5,375
tokens. The 37 normalized reference phrases previously visible to the
reader remained visible. The median change in their first occurrence was
25.2% of the context length by normalized character position.
[Lost in the Middle](https://aclanthology.org/2024.tacl-1.9/)

A local control retained the first three original passages in place and
grouped the remaining passages. The median position change fell to 13.1%
on the same 37 phrase matches. This control averaged 5,354 tokens over
all 715 questions. Only the full grouping policy entered the paid replay.

Seed 120672 selected 24 questions per type before scoring. The paired
replay used the same original answer and judgment prompts and pinned
`deepseek-v4-flash-0731` for both roles.

| Policy | Correct | Mean evidence tokens |
| --- | ---: | ---: |
| Selective original reads | 90/144 | 5,729 |
| Same excerpts grouped by original discussion | 88/144 | 5,470 |

Nine questions improved and 11 regressed (two-sided exact paired
p = 0.824). Abstention moved from 14/24 to 16/24. Knowledge update and
multi-hop each moved from 14/24 to 12/24. Overall accuracy differences
remain uncertain at this sample size. The replay cost at most CNY 4.7933
before cache discounts. The independent audit replayed all 144 judgments
from the recorded responses and settled 294 successful calls. The policy
remains a local benchmark prototype. The full benchmark reference remains
470/715.

### Learn retrieval signals from real reply pairs

The local index uses replies between different roles in the same declared
discussion. For each original parent, it selects a control message from
the same role and discussion at a nearby time. After splitting by parent
ID, 61,104 pairs trained the models and 6,776 were held aside. The
lexical variant learns terms that co-occur across replies more often than
in the matched controls. The dense variant uses a regularized projection
to move the existing BGE query vector toward the parent and away from
its control. Its adjustment strength is chosen on held-out archive pairs
reserved for calibration. GroupMemBench answer text and judgments are
absent from training and ranking.
[Statistical translation for information retrieval](https://www.cse.iitb.ac.in/~soumen/readings/papers/BergerL1999xlate.pdf)
[Learning retrieval without labeled questions](https://aclanthology.org/2022.naacl-main.193/)

Among 1,162 separately held-out reply queries, the dense adaptation
raised first-place parent recovery from 505 to 557 and top-five recovery
from 810 to 841. Candidate parents shared the original role and discussion.
On the 715 actual GroupMemBench questions, the same adaptation changed
short-reference coverage among the first 240 candidates from 63 to 62.
Complete messages behind the fixed-budget previews covered 50 old errors
with either dense policy. The lexical variant moved candidate coverage
from 54 to 52, with 49 matches per policy behind the previews. The prior
MiniLM previews covered 51 of the 130 eligible old errors.

A third arm uses questions explicitly asked in the public archive and
their matching direct replies. It builds two routes. One fits the dense
projection from the question text to its reply. The other finds similar
archived questions and opens their original replies. The former trained
on 7,979 pairs and improved top-five reply recovery from 714 to 739 over
1,031 held-out archive queries. Four domains supplied 8,871 original
question messages. The query encoder and reply index were frozen before
examining GroupMemBench reference strings. The projection covered 66 of
the 130 short references among its first 240 candidates. Linking from a
similar archived question directly to its replies covered 16. Their
fixed-budget previews exposed full messages with a reference match in
50 and 47 cases, respectively.

Adding the new candidate pools to the three previous graph and sparse
lists moved the union's coverage from 64 to 73 of the 130 old errors.
This counts candidate availability before sending previews to the model.
The audit verified 414,008 source offsets across 4,290 experimental decks.

### Shared metadata in source previews

The compact formatter lists each channel and phase combination and each
speaker and role combination once. Each preview still shows its original
message ID, timestamp, and excerpt with whitespace collapsed. The
benchmark selector supports this layout through
`selection_prompt(..., compact=True)`.

Across 715 questions, the same MiniLM previews averaged 5,173 tokens
with shared metadata and 6,067 tokens in the original layout. The
compact layout preserved every MiniLM preview and fit 21.3 additional
excerpts per question on average under the original per-question preview
ceilings. The experiment compared two candidate blends using the same
existing previews, packing rule, and ceiling.

| Preview policy | Full-message matches out of 130 | Displayed phrase matches out of 130 | Longer-answer full-message matches out of 51 |
| --- | ---: | ---: | ---: |
| Original MiniLM previews | 51 | 36 | 23 |
| Compact with lexical, dense, and graph candidates | 53 | 36 | 24 |
| Compact with the archived-question projection added to the dense lane | 54 | 36 | 24 |

The audit rebuilt both compact variants against the original archive and
verified 167,957 excerpt offsets. It reproduced all 715 archived default
selector request fingerprints and verified all 715 compact prompt budgets.
A separate 96-question selector preflight validated the formatted inputs
locally. The reply-learning and compact
preview experiments made zero paid API calls. These are evidence-coverage
and token-budget results. The full DeepSeek-V4-Flash score is 470/715.

### Time windows as a directory for original sources

The local directory splits each declared channel, phase, and topic when
the archive goes more than a day without a message in that discussion.
It indexes up to 24 consecutive messages per window with a 12-message
stride. A keyword score and the centroid of the existing dense vectors
rank each window. Original messages receive part of the highest window
score around them and retain their own text, speaker, and timestamp.
A separate arm propagates relevance along explicit reply links within
the same discussion, where the reply follows its parent by up to five
days. Across four domains, the directory contains 9,846 windows and
81,510 reply links. The retrieval inputs are original conversations and
the question text.
[Claude Code's on-demand topic reads](https://code.claude.com/docs/en/memory#how-it-works)

Among 130 previously missed questions with a short matchable reference,
the first 48 direct candidates covered 36. The time-window route covered
41, the reply route covered 36, and the combined route covered 39. At
240 candidates the corresponding counts were 64, 63, 64, and 64.
Adding either the direct or combined route to the previous wide compact
selector changed the visible short-reference count from 36 to 37. None
of the arms exposed additional long-reference matches in the rendered
wide previews.

The short-list replay retained the first 12 original previews and used a
2,400-token ceiling for each policy. It rebuilt all 715 questions with
the same scope labels, preview formatter, and source-span rules.

| Short preview policy | Short matches in original messages out of 130 | Short matches displayed out of 130 | Long matches displayed out of 51 |
| --- | ---: | ---: | ---: |
| Previous compact order | 36 | 26 | 8 |
| Direct message search | 39 | 24 | 10 |
| Time-window search | 42 | 27 | 10 |

The time-window list averaged 43.2 previews and 2,294 tokens. It exposed
four short-reference matches missed by direct search and lost one. The
two independent replays checked 251,798 wide-preview offsets and 91,712
short-list offsets. These phrase checks measure evidence exposure.

Seed 120693 sampled 16 cases per question type for a paired DeepSeek
replay. The short-list selector reused the original selection prompt and
opened canonical source messages. The reader and judge used the same
prompts and pinned `deepseek-v4-flash-0731` snapshot as the wide-preview
comparison. The reader kept the same first three starting passages and
the same per-question evidence ceiling. The short-list variant changed
both the order and the number of previews available to the selector.

| Policy | Correct | Mean selector preview tokens |
| --- | ---: | ---: |
| Selective original reads with wide previews | 61/96 | 6,319 |
| Time-window short list | 56/96 | 2,293 |
| Retrospective replay of short list with widening | 54/96 | 4,275 |

With the short list, four questions improved and nine regressed
(two-sided exact paired p = 0.267). The final reader averaged 5,606
evidence tokens with either policy. Multi-hop changed from 10/16 to 6/16.
In the four multi-hop regressions, at most two of the originals opened
by the wide selector were reopened by the short selector. The widening
rule used only the opened source count and coverage of rare question
terms. It widened on 30 cases and replayed the stored wide verdicts on
those cases.

The independent audit on main snapshot `e6689c0` reconstructed the 96
reader contexts, 784 original-message opens, and 94 new judgments. It
verified two reused verdicts and all 288 successful requests. The pilot
cost at most CNY 4.113336 before cache discounts. The cumulative upper
cost is CNY 285.624521 of the CNY 350 budget. The narrow route remains
an experimental alternative. The full selective-read score is 470/715.
[Model Studio model pricing](https://help.aliyun.com/zh/model-studio/model-pricing)

### Independent archive readers with source-backed consolidation

A larger architecture trial runs two readers over distinct sets of
original conversations. One reads chronological windows near the
baseline retrieval. The other derives up to three complementary searches
from the question and asking user, opens conversation windows around their
matches, and excludes messages delivered to the first reader. Each route
can read up to 12,500 source tokens and returns an answer or partial answer
with verbatim supporting excerpts. The verifier checks source IDs and
character offsets against the original messages delivered to each reader.
[Independent reading and inter-passage verification](https://aclanthology.org/2025.findings-acl.354/)

A consolidation call receives the frozen baseline answer and passages,
both supported candidate answers, and their verified excerpts. It can
retain the existing answer or replace it with a response that cites at
least one supplied original. This trial balances the sample across six
question types, with eight cases per type (seed 120701). It excludes the
96 short-window pilot questions. The experiment used the same pinned
`deepseek-v4-flash-0731` deployment for planning, reading, consolidation,
and the frozen judging prompt. Reference answers enter the judge only.

| Policy | Correct |
| --- | ---: |
| Frozen selective original reads | 33/48 |
| Focused reader, with verified excerpts | 29/48 |
| Independent search reader, with verified excerpts | 17/48 |
| Source-backed consolidation | 30/48 |

Consolidation rescued four questions and regressed seven (two-sided exact
paired p = 0.549). The two readers together read a mean of 22,446 archive
tokens per question. On 11 baseline failures at least one reader supplied
a correct candidate with verified excerpts. Consolidation kept four of
those correct answers and missed seven. In five of the seven misses, it
retained the baseline answer. In six of the seven regressions, it wrote a
different answer from both its available candidates after normalization.

The union of the baseline, supported reader answers, and consolidated
answers was correct on 44 of 48 cases when chosen retrospectively with
reference judgments. On the same cases, the earlier five full-run
policies jointly covered 38/48. Adding the new outputs increased that
retrospective coverage to 46/48. Eight of the ten questions missed by all
five earlier policies gained a correct output. Three of those eight
appeared in the final consolidated answers. These unions measure the
availability of correct candidates for a future answer selector.

The audit on main snapshot `a62e847` reconstructed all 48 source pairs,
including 47 with a distinct second source set. It verified 11,971
original-message occurrences, 298 verbatim excerpts, 104 new judgments,
and all 316 successful requests. The trial cost at most CNY 10.526250
before cache discounts. The cumulative upper cost is CNY 296.150771 of
the CNY 350 budget. The architecture remains a benchmark prototype. The
full verified result is 470/715.

### Select an existing answer using original evidence

The selector receives the original frozen answer, the independent
readers' supported candidate answers, and the same source passages and
excerpts supplied to consolidation. Each candidate receives an anonymous
number. Identical answer strings share one candidate. The selector
returns a number and visible evidence references. The runtime returns
the selected answer verbatim. It retains the existing answer when the
output is invalid or the policy has no decisive choice.

The first and reverse-order calls assign candidate numbers by displayed
position and use the same source evidence. The agreement policy accepts
a choice only if both calls name the same candidate. If the calls
disagree, the review policy checks the finalists against the same source
packet. The review call also returns an existing candidate number. This
controls whether apparent gains depend on ordering or rewriting.
[Balanced position calibration](https://aclanthology.org/2024.acl-long.511/)

The first replay uses the same 48 questions and frozen candidate
judgments as the independent-reader experiment. Each selection request
contains the question, asking user, unchanged candidate texts and the
original conversation evidence. Reference answers and verdicts are
excluded from the selection requests. Five cases have only one distinct
candidate and reuse the original answer without an API call.

| Policy on the same 48 questions | Correct | Rescues | Regressions |
| --- | ---: | ---: | ---: |
| Original selective reads | 33 | 0 | 0 |
| Previous answer-writing consolidation | 30 | 4 | 7 |
| First selection | 34 | 4 | 3 |
| Agreement across both orders | 34 | 3 | 2 |
| Review disputed choices | 31 | 3 | 5 |

The first and reverse-order evaluations returned different selections in
21 of the 43 multi-candidate cases. On 11 baseline misses a correct alternative was
available. Review recovered three. No selector nominated a correct answer
on six of those misses, and review discarded a correct nomination on two.
The source packet averaged 5,960 tokens and preserved all 298 previously
verified excerpts. Replay reproduced the 105 paid calls and every
selection from their logged responses. The upper cost was CNY 5.071107,
for a cumulative upper cost of CNY 301.221878. The wider fresh cohort was
frozen independently before evaluating the results.

### Search the archive for evidence that distinguishes candidate answers

The next comparison keeps candidate answers frozen and searches for new
verbatim evidence before the first selector call. The control ranks
original messages using the question, nearby reply links and the relevant
phase. The targeted policy additionally searches for distinctive values
and phrases from each proposed answer, including calendar aliases, then
alternates the resulting source lists. It can open a related original
reply or parent in the same discussion. No reference answers enter these
queries. Both policies keep the original evidence and use the same limit
of sixteen new original messages and 2,850 additional tokens per case.

Both selectors see identical candidate order, use the same system
prompt, and reuse the stored grade of the selected verbatim answer. The
43 cases with distinct alternatives receive one extra model call per
policy. The five single-candidate cases preserve their earlier results.

Each arm opened sixteen new sources on each of its 43 active cases. The
question-only arm averaged 1,873 additional tokens and the candidate-driven
arm averaged 1,882. The initial run scored 31/48 with each policy, compared
with the frozen baseline of 33/48. Four questions improved with
candidate-driven search relative to question-only search and four
regressed. The selector cited new sources on six question-only cases and
eleven candidate-driven cases. One of the latter three baseline rescues
cited a newly opened message. The audit reconstructed 1,376 original
message occurrences and 86 requests. The upper cost was CNY 4.768173.

Both studies then replayed truncated or empty replies with thinking
disabled and a 4,096-token completion ceiling. Complete replies were
reused. The first study had twelve truncated outputs in the original log.
After replaying the earlier votes, eleven required a retry and two
newly disputed cases required a review. The evidence-search study
retried five outputs. All sixteen retried calls returned complete text.

| Policy after recovery | Correct out of 48 |
| --- | ---: |
| Frozen selective original reads | 33 |
| First selection | 34 |
| Agreement across both orders | 35 |
| Review disputed choices | 32 |
| Question-only search and selection | 32 |
| Candidate-driven search and selection | 31 |

Agreement rescued four cases and regressed two (two-sided exact paired
p = 0.688). Candidate-driven search gained four and lost five relative
to question-only search. The held-out cohort of 60 questions remains
frozen for an independent evaluation of a more promising policy. The
recovery audit reproduced all eighteen new calls and every final choice.
Recovery cost at most CNY 0.405549. These two studies and recovery cost
at most CNY 10.244829 combined. The cumulative upper cost was CNY
306.395600 of the CNY 350 budget. The verified full score is 470/715.

### Bind a second lookup to a verified original source

This stage searches for a source-backed intermediate value, such as a
project name, speaker, artifact, or dated event. The first call receives
up to 21 original messages. A returned value must match an exact excerpt
in one visible message or its recorded speaker. The follow-up looks for
the whole phrase, the same author, or a verified direct reply. A before
or after search checks timestamps against the first message. The model
never receives an archived answer or reference answer during retrieval.
[Interleaving retrieval with multi-step reasoning](https://aclanthology.org/2023.acl-long.557/)

Seed 120734 selected 48 cases, eight per question type, outside both
preceding study cohorts and the reserved 60-case holdout. Both active
arms see the same frozen passages and source records for any verified
intermediate value. Each arm can append up to twelve new original
messages and 2,400 source tokens. The final answerer and judge use
the frozen prompts and the pinned `deepseek-v4-flash-0731` model. When
the final inputs match, the two arms reuse the same answer and verdict.

| Policy | Correct out of 48 | Mean added source tokens |
| --- | ---: | ---: |
| Frozen selective original reads | 36 | 0 |
| Question-only follow-up | 38 | 1,458 |
| Verified-value follow-up | 38 | 1,444 |

The first stage accepted eighteen bridge values. In nine cases they
led to a new path and changed the final context. All nine retained the
question-only verdict. Both variants rescued four and regressed two
relative to the frozen baseline (two-sided exact paired p = 0.688).
The audit verified 1,007 seed source occurrences, 70 source edges and
152 paid requests. The study cost at most CNY 2.372322 before cache
discounts.

### Select a verified source pointer by number

The second pilot generates a menu of original-source values before
calling the model. Each entry carries the source ID and exact character
range for a text value, a recorded author, or a direct reply link. The
model chooses pointer and question-focus numbers. The runtime validates
each selection and looks for additional original evidence. Where the
lookup produces no path, it reuses the question-only context and verdict.
This experiment used the same 48 development questions and source limits.

The menu supplied a mean of 33.4 pointers per question. The model chose
42 pointers. Twenty-eight questions gained a verified path and changed
the question-only context, compared with nine in the first pilot. The
pointer policy scored 35/48, with three regressions and zero rescues
relative to the question-only reader. Two regressions changed the
predicted day. The third retained July 29 and omitted the year, which the
frozen judge marked wrong. The audit verified 1,602 menu entries, 249
source edges, and 100 paid requests. The pointer pilot cost at most CNY
1.237857 before cache discounts.

The forty-eight-question sample contained eight multi-hop cases that
were already correct for the frozen reader. A separate diagnostic drew
36 known misses, twelve each from multi-hop, knowledge update, and term
ambiguity. It excluded the earlier development cases and the 60 reserved
holdout questions. The original score is zero by construction. The new
policy keeps the first six question-only additions before taking any
pointer-conditioned sources. Both arms use the same answerer, judge,
and additional-source limit as in the preceding trial.

| Known-miss category | Question-only follow-up | Protected pointer follow-up |
| --- | ---: | ---: |
| Multi-hop | 1/12 | 2/12 |
| Knowledge update | 5/12 | 4/12 |
| Term ambiguity | 2/12 | 2/12 |
| All known misses | 8/36 | 8/36 |

Protected follow-up added verified links in twenty cases. Compared with
question-only follow-up it rescued one multi-hop case and regressed one
knowledge-update case. The two arms averaged 1,400 and 1,403 extra source
tokens, respectively. These counts describe a diagnostic subset selected
for baseline failures. The audit verified 864 original source occurrences,
107 links, and 142 paid requests. This diagnostic cost at most CNY
2.563194 before cache discounts.

The three studies cost at most CNY 6.173373 combined. The cumulative
upper cost was CNY 312.568973 of the CNY 350 budget. The independent
60-case cohort remains reserved. The verified full benchmark result is
470/715.

### Source-grounded event annotations

Seed 120754 selected 60 questions on main snapshot `421d1dc`. It
excluded the recent lookup and answer-selection cohorts, including the
reserved 60-question holdout. The experiment pooled 1,236 messages
from the frozen evidence and additional search results. Extraction saw
only the source messages and their metadata. It proposed 1,040 event
records and retained 786 after checking the quoted character ranges,
subject, actor, and date literals against the originals. Event roles
distinguish deadlines, plans, and decisions from the time a message
was posted. The source check establishes provenance for the quoted
fields. The assigned event type and status are model annotations.
[Event coreference and event arguments](https://aclanthology.org/Q15-1037/)

Both active arms kept every frozen passage and appended the same 13
original messages and the same exact excerpts per question. The second
arm added typed annotations and marked direct replies with an identical
distinctive event subject in the same discussion. Three questions had
one or more of those links. Both arms used the frozen answer and judge
prompts with `deepseek-v4-flash-0731`.

| Question type | Frozen selective reads | Raw additions | Raw additions with event annotations |
| --- | ---: | ---: | ---: |
| Temporal | 10/12 | 11/12 | 12/12 |
| Multi-hop | 11/12 | 11/12 | 11/12 |
| User implicit | 5/6 | 5/6 | 4/6 |
| Term ambiguity | 9/12 | 8/12 | 10/12 |
| Knowledge update | 10/12 | 8/12 | 7/12 |
| Abstention | 4/6 | 4/6 | 3/6 |
| All | 49/60 | 47/60 | 47/60 |

The event annotations rescued six questions and regressed six relative
to the matched raw additions (two-sided exact paired p = 1.000).
Mean reader evidence grew from 7,950 to 8,349 tokens. This
category-balanced pilot had a higher frozen score than the full
benchmark. The event prototype remains a local experiment, and the
reserved holdout was unused. The verified full score is 470/715.

The offline audit replayed 72 extraction calls, 120 answer calls, and
87 judge calls. These used 1,185,099 input tokens, including 464,640
cache hits, and 248,987 output tokens. Across the two stages, the cost
upper bound before cache discounts was CNY 5.796180. Carrying in the
previous CNY 312.568973 gives CNY 318.365153 used and CNY 81.634847
remaining under the CNY 400 project cap. The local evidence and usage
ledgers are under `bench-results/groupmem-event-identity-20261207/`.

### Independent discussion selection from the same originals

This pilot separates the discovery of relevant originals from the
reader's use of them. For each question, lexical and dense candidates
identify up to four discussions. Within a discussion, the index offers
chronological sources matched to the question, original replies, and
candidate changes. Both variants can search the same original messages,
averaging 83.8 messages and 8,969 source tokens per question. One model
call sees the combined deck in the global arm. The other arm reads
each discussion separately and interleaves source selections. The
selector can nominate a direct answer, a later change, a contradiction,
an explicit open issue, or a required linking fact. Every nomination
has to supply a contiguous excerpt from an advertised source. Both
final readers keep all frozen passages and can append at most ten
canonical originals and 2,000 source tokens.
[Sufficient Context](https://arxiv.org/abs/2411.06037)

Seed 121044 on main snapshot `d55faec` selected 48 cases, balanced
within each category between previous successes and misses. The
reserved 60-case holdout and recent pilot cohorts were excluded. Both
variants use the frozen answer and judge prompts on
`deepseek-v4-flash-0731`.

| Question type | Frozen selective reads | Global selection | Independent discussions |
| --- | ---: | ---: | ---: |
| Knowledge update | 8/16 | 9/16 | 7/16 |
| Abstention | 8/16 | 9/16 | 8/16 |
| Multi-hop | 4/8 | 5/8 | 3/8 |
| Term ambiguity | 4/8 | 2/8 | 3/8 |
| All | 24/48 | 25/48 | 21/48 |

The global policy rescued four and regressed three against the frozen
reader. Independent discussions rescued one and regressed four.
Comparing the active arms directly, splitting the discussion reads
rescued three and regressed seven (two-sided exact paired p = 0.344).
The arms added an average of 646 and 744 source tokens respectively.

A post hoc check used five-word reference phrases that were absent
from the question and occurred in at most 24 archive messages. Seven
of the eight previous knowledge-update misses were eligible. Five had
new matching phrases in the shared candidate decks, and two had
matches in the frozen evidence. Global selection opened new matches in
four of the seven cases and answered one of those four correctly.
Independent discussions opened new matches in two and answered neither
correctly. Phrase matches measure availability of potential clues, and
the references were used only in this diagnostic.

The audit replayed 379 calls and verified 625 selections against
originals. This used 1,464,455 input tokens, including 264,192 cache
hits, and 177,114 output tokens. The cost upper bound was CNY 5.987391
before cache discounts. The cumulative upper cost is CNY 324.352544
of the CNY 400 project budget, with CNY 75.647456 remaining. Local
receipts and scripts are under
`bench-results/groupmem-partitioned-evidence-20261207/`.
Both variants remain development experiments. The verified full score
is 470/715.

### Isolate a verified decision message

The sixteen knowledge-update cases from the preceding pilot were used
for a diagnostic on main snapshot `85d2781`. For each case, an original
message was checked manually against the question and reference. The
complete canonical message was reconstructed using the original ID,
speaker, timestamp, discussion and text. Ten of those messages were
already present in the frozen evidence. Ten explicitly described
changes. Six described the reference-aligned action as a proposal,
which was recorded separately from the model input.

The experiment used the frozen reader and judge prompts and pinned
`deepseek-v4-flash-0731` for all four inputs. The re-answer with the
frozen evidence estimates variation between runs. The three other
variants see the verified original on its own, after all the frozen
evidence, or before all the frozen evidence. The reference text is
never supplied to the reader itself.

| Evidence in the reader request | Correct out of 16 | Mean evidence tokens |
| --- | ---: | ---: |
| Frozen evidence, answered again | 9 | 6,132 |
| One manually verified original | 14 | 169 |
| Frozen evidence, then the verified original | 10 | 6,301 |
| Verified original, then the frozen evidence | 10 | 6,301 |

The archived result was 8/16. For its eight misses, the same-context
replay rescued one. The isolated original rescued seven, and each
combined variant rescued two. In two of those misses the complete
verified message had already been available to the reader. One
previous success regressed when the source was isolated. The isolated
answer in that case stated the editor of record, the new editing
responsibility, the template, and the weekly cadence, and the frozen
judge returned a negative verdict. All scores use the logged judge
verdicts.

The manually verified originals were selected with reference answers.
These scores measure reading conditions and give no retrieval or
leaderboard result. The audit reconstructed all sixteen source ranges
and 128 calls. The diagnostic cost at most CNY 1.632210 before cache
discounts.

#### Select the decision source automatically

The source-only prototype adds a candidate index over wording that
signals a replacement, a revision, or a contrast with an earlier
state. It retains proposals as candidates with a separate marker.
The ranker uses matching terms, declared discussion scope, and the
same dense pool available to the comparator. It uses canonical
message content, author, time, and discussion metadata, and receives
no benchmark answers or decision labels.

The automatic comparison froze 32 other knowledge-update cases (seed
121058), with sixteen previous successes and sixteen previous misses.
Both selectors use the same prompt and can inspect up to twelve
originals. They choose at most one message. The runtime requires its
advertised ID and a unique verbatim quote. The reader sees the full
selected original and the original answer prompt. One arm also
retains the frozen evidence. If the selector supplies no verified
source, the archived context and verdict are reused.

| Reader input | Correct out of 32 | Previous misses rescued | Previous successes regressed |
| --- | ---: | ---: | ---: |
| Frozen selective reads | 16 | 0 | 0 |
| One dense-selected original | 8 | 0 | 8 |
| One revision-index-selected original | 10 | 3 | 9 |
| Same revision-index original before frozen evidence | 15 | 2 | 3 |

The dense selector returned 26 sources and the revision selector
returned 25. They chose the same source on two questions. On the 25
cases with a verified revision-index selection, the original by
itself and the same original with frozen evidence agreed on eighteen
verdicts. Retaining the evidence restored six and lost one. In a
telemetry question, the selected original explicitly replaced a
split key with a composite key. The isolated answer described the
old key, and the reader with the broader evidence used the composite
key. Other regressions used a nearby proposal or left out a requested
qualification.

An offline check on 29 previously missed questions outside the manual
review with matchable reference phrases found a phrase-bearing source
in the first twelve candidates for ten revision-index cases and six
dense cases. This check measures clue availability and leaves the
end-to-end results above as the performance test. An initial aggregate
phrase scan included knowledge-update questions from the reserved
cohort. The reported counts exclude that cohort, and neither reader
experiment used it.

The automatic run replayed 219 calls and cost at most CNY 1.387422
before cache discounts. Both experiments used 630,647 input tokens,
125,299 output tokens, and at most CNY 3.019632 combined. This moves
the cumulative upper cost to CNY 327.372176, with CNY 72.627824
remaining of CNY 400. Local scripts and receipts are under
`bench-results/groupmem-verified-decisions-20261207/`. The automatic
strategies remain development experiments. The verified full result
is 470/715.

### Separate a former value, replacement, and adoption status

On main snapshot `ac9d527`, the compiler received a question and
canonically rendered messages already visible to the reader. It
looked for a same-source replacement scoped to the question and
located the former value, replacement, transition cue, and any
condition by original character offsets. Each reader retained the
complete frozen context. The control put the resulting verbatim
excerpt first. The treatment put the same excerpt first and added
field labels and copied spans. A proposal or condition remained
explicitly labeled. A recorded change does not establish the author's
authority. Both readers and the judge used the same frozen prompts and
`deepseek-v4-flash-0731`.
[When Facts Change](https://aclanthology.org/2026.findings-acl.103/)

The sample reused the preceding 32 automatic-selection cases and
added another 16 knowledge-update cases, six previous misses and ten
previous successes. On the reused cases the anchor is the reader
context with the previously selected revision and frozen evidence. On
the additional cases the anchor is the original frozen evidence. The
reserved cohort was excluded. Both arms reused the anchor verdict
when the compiler produced no verified record.

The first compiler required the model to copy one long witness
containing both values verbatim. It produced four usable records in
48 cases. The second compiler located each field independently,
matched through whitespace differences, and rendered the original
text from verified offsets. It could keep a replacement even when
the source did not state the previous value. This yielded 19 usable
records, eleven with an independently located former value. Ten
were recorded changes, seven were proposals, and two were conditional.

| Compiler and reader input | Correct out of 48 | Cases with a verified record |
| --- | ---: | ---: |
| Frozen selective reads | 26 | — |
| Saved anchor contexts | 25 | — |
| Long copied witness, original excerpt only | 25 | 4 |
| Long copied witness, excerpt with version fields | 25 | 4 |
| Independent source offsets, original excerpt only | 25 | 19 |
| Independent source offsets, excerpt with version fields | 25 | 19 |

All nineteen active pairs in the second run produced different answer
text and the same correctness verdict. Eleven were correct. On the
sixteen additional cases both active arms answered 11 correctly,
compared with 10 for the frozen evidence. On the 32 reused cases both
active arms answered 14 correctly, compared with 15 for the saved
anchor. The matched result leaves the formatting policy as a
development experiment.

The audits replayed 190 calls, preserved every anchor passage, and
checked the exact source offsets. Both runs used 577,774 input tokens,
including 44,544 cache hits, and 64,277 output tokens. Their cost upper
bound was CNY 2.311815 before cache discounts. The cumulative upper
cost is CNY 329.683991, with CNY 70.316009 remaining of CNY 400.
Local scripts and receipts are under
`bench-results/groupmem-decision-patch-20261207/` and
`bench-results/groupmem-decision-roles-20261207/`.
The verified full result is 470/715.

### Join two retrieval facets through original sources

The prototype builds a short search for each requested fact. Flash
sees the question and asking user and each planned search must cite an
anchor copied from the question. Lexical matches and the archived
dense rankings produce separate candidate lists. The join walks
original replies and shared document references, ticket identifiers,
or distinctive titles. Candidate endpoints must score on opposite
facets. Both final readers preserve the frozen answer context, see
the same candidate universe, and have space for up to eleven original
messages and 2,300 extra source tokens. The joined reader protects
the first four direct candidates and gives complete source pairs
priority over the rest of the rank list. The reader receives the
original messages. It uses the frozen answer and judge prompts on
`deepseek-v4-flash-0731`.
[End-to-End Beam Retrieval for Multi-Hop Question Answering](https://aclanthology.org/2024.naacl-long.96/)

The initial development sample used main snapshot `41061a8` and
seed 121087. It selected 24 multi-hop, twelve term-ambiguity and
twelve temporal cases, balanced between prior misses and successes
within each type. The reserved cohort and four recent development
cohorts were excluded.

| Policy on 48 development questions | Frozen | Independently ranked sources | Prioritize connected sources |
| --- | ---: | ---: | ---: |
| Question-generated facets | 24 | 28 | 29 |
| Complementary question terms and novel-pair priority | 24 | 26 | 27 |

The initial join rescued seven and regressed two relative to the
frozen reader. The independent ranking rescued seven and regressed
three. Flash generated two facets for eight questions. In those eight
the join changed the final context and rescued one compared with the
independent ranker. The two arms averaged 1,273 and 1,277 extra source
tokens respectively. The audit verified 24 selected links and
replayed 145 calls.

The follow-up reused the saved plans and added a second search from
other original question terms when available. It also required at
least one endpoint of any prioritized pair to be outside the flat
reader's selected set. This changed 21 contexts. The connected arm
rescued two and regressed one against its matched independent arm.
Scores from the two protocols share the same development questions.
The follow-up reused exact previous contexts and replayed 39 new
calls. The initial and follow-up cost bounds were CNY 2.442264 and
CNY 0.790104 before cache discounts.

The original retrieval policy was then run with the same code on a
disjoint 64-question validation set (seed 121094). It included 32
multi-hop questions, 16 term-ambiguity questions, and 16 temporal
questions, each category balanced between prior successes and misses.
The frozen reader scored 32/64, the independent ranker 34/64, and the
joined ranker 36/64. The join rescued five and regressed one against
the frozen reader (two-sided exact paired p = 0.219). It rescued four
and regressed two against the independent ranker (p = 0.688). It
changed thirteen contexts and selected 39 original-source links.

Across the 48 development cases and 64 validation cases with the
original policy, the frozen reader scored 56/112, the independent
ranker 62/112, and the joined ranker 65/112. The result supports
testing the two-search supplement on broader samples. The
matched joined-versus-independent difference is three correct
answers, and all 112 cases come from three selected question types.

The validation audit replayed 199 calls at an upper cost of CNY
3.214308 before cache discounts. All three runs used 1,209,853 input
tokens, including 278,016 cache hits, and 313,013 output tokens.
The combined cost upper bound was CNY 6.446676. The cumulative upper
cost is CNY 336.130667, leaving CNY 63.869333 of CNY 400. The local
scripts and receipts are under `bench-results/groupmem-joined-facets-20261207/`,
`bench-results/groupmem-joined-novelty-20261207/`, and
`bench-results/groupmem-joined-validation-20261207/`.
The verified full benchmark result is 470/715.

### Test retrieval depth across all six question types

On main snapshot `8bf6b23`, seed 121099 drew sixteen questions per
type without balancing them by their saved verdicts. The 96 cases
exclude the preceding two joined-retrieval cohorts, the reserved
cohort, and the specified related development cohorts. The local
index and question-only planner match the preceding study.

The two bounded variants add up to eleven original messages and
2,300 source tokens. The depth variant retains every original seen
by the bounded connected policy, in the same order. It continues in
the shared candidate rank list up to 26 original messages and 4,500
additional source tokens. All three retain the frozen starting
evidence. The same `deepseek-v4-flash-0731` reader and judge prompts
score each resulting context. This comparison measures broader
reading of the same retrieval deck.
[Long-Context LLMs Meet RAG](https://arxiv.org/abs/2410.05983)

| Question type | Frozen selective reads | Independently ranked | Connected sources | Connected with deeper reads |
| --- | ---: | ---: | ---: | ---: |
| Abstention | 11/16 | 11/16 | 12/16 | 9/16 |
| Knowledge update | 5/16 | 6/16 | 7/16 | 8/16 |
| Multi-hop | 12/16 | 14/16 | 14/16 | 13/16 |
| Term ambiguity | 8/16 | 6/16 | 6/16 | 6/16 |
| Temporal | 14/16 | 13/16 | 13/16 | 14/16 |
| User implicit | 12/16 | 9/16 | 9/16 | 12/16 |
| All | 62/96 | 59/96 | 61/96 | 62/96 |

The connected policy rescued nine and regressed ten against the
frozen reader. Widening rescued eight and regressed seven relative to
the bounded connected policy (two-sided exact paired p = 1.000).
Against the frozen reader it rescued seven and regressed seven.
The bounded connected variant added a mean of 1,344 evidence tokens.
The deeper variant added 3,189 and added 1,436 more original-message
occurrences across the sample. A post hoc selection of the correct
answer among all four policies using the reference verdicts would
cover 73/96 cases. This union measures candidate-answer headroom on
the sample.

Among 24 previous misses eligible for a literal phrase check, the
deeper context exposed one matching source absent from the bounded
context. Inspecting the complete shared candidate rank list found a
matching source in four cases. The archived dense top 240 matched
17 cases before excluding already visible originals and nine after
that exclusion. Reference phrases were used only for diagnostics
after candidate retrieval.

A local MiniLM cross-encoder then reranked the same top-240 dense
bank after excluding already displayed sources. Both rankers could
deliver eleven new original messages within 2,300 source tokens.
Among the 24 eligible misses, the original dense order exposed a
matching source in three cases and the local reranker exposed one in
five. The rank-fusion arm exposed matches in three cases. This is a
source-availability diagnostic on the same 96 questions. It made
no paid calls and generated no new reader or judge verdicts.

The offline audit replayed 459 requests, reconstructed the two
bounded contexts, and checked that the deeper context preserved
the connected evidence prefix on all 96 cases. The run used
1,718,031 input tokens, including 749,824 cache hits, and 298,739
output tokens. The upper cost was CNY 7.842744 before cache discounts.
The cumulative upper cost is CNY 343.973411, leaving CNY 56.026589
of CNY 400. The local scripts and receipts are under
`bench-results/groupmem-broad-depth-20261207/`.
The verified full benchmark result is 470/715.

### Keep the deep candidate bank visible during reranking

The preceding depth test identified promising sources in the dense
bank beyond the bounded retrieval stage. The new comparison keeps
one bank of up to 240 dense candidates, with already displayed
originals excluded. Both selectors see the same source previews,
which are reconstructed from original character offsets. The local
MiniLM cross-encoder scores the excerpts individually. The staged
reader splits the ranked bank into interleaved groups of at most 40
originals, nominates up to four IDs from each, and ranks the opened
originals jointly in a second call. Every ID must belong to the
displayed group or shortlist. Both readers retain the frozen context
and can add up to eleven canonical originals and 2,300 source tokens.

The design adapts grouped candidate selection from ListT5 and
identifier-based list ranking from RankGPT. RankGPT's ablation
tested several window sizes including 40. Its overlapping windows
and ListT5's separately trained model are distinct from the
interleaved groups with an untuned language model tested here.
RankRAG motivates checking downstream answers after context
selection. This comparison uses `deepseek-v4-flash-0731`, the frozen
answerer and judge prompts, and no task-specific fine-tuning.
[ListT5](https://aclanthology.org/2024.acl-long.125/)
[RankGPT](https://aclanthology.org/2023.emnlp-main.923/)
[RankRAG](https://proceedings.neurips.cc/paper_files/paper/2024/hash/db93ccb6cf392f352570dd5af0a223d3-Abstract-Conference.html)

On main snapshot `8a22312`, seed 121105 selected ten questions from
each of the six categories. It excluded the reserved cohort and the
listed recent study cohorts, including the earlier 96-case depth
experiment. The primary comparison is staged versus pointwise
selection on the matched answer task. The frozen result serves as
an additional control. End-to-end rescues and regressions inform
whether the policy merits larger-scale testing.

| Question type | Frozen selective reads | Local pointwise rerank | Staged listwise selection |
| --- | ---: | ---: | ---: |
| Abstention | 8/10 | 7/10 | 8/10 |
| Knowledge update | 8/10 | 5/10 | 6/10 |
| Multi-hop | 7/10 | 6/10 | 6/10 |
| Term ambiguity | 7/10 | 6/10 | 7/10 |
| Temporal | 10/10 | 10/10 | 10/10 |
| User implicit | 8/10 | 8/10 | 7/10 |
| All | 48/60 | 42/60 | 44/60 |

The staged policy rescued five and regressed three relative to the
local ranker (two-sided exact paired p = 0.727). It rescued two and
regressed six against the frozen reader. Both policies saw a mean of
227 candidates per question. The staged reader added a mean of 6.7
originals and 811 tokens, compared with 11 originals and 1,353
tokens for the local reader. The frozen result on this particular
cohort is higher than on the 715-question benchmark. These scores
describe the paired sample.

In a literal reference-phrase diagnostic, 27 cases had at least one
rare matching phrase in the domain. Eight had a matching original in
the candidate bank, five displayed a match in a preview, four
passed a match to the shortlist, and three opened a matching original
in the staged answer context. The local reader opened a matching
original in four. Of the eight eligible previous misses, two had
a matching candidate and one showed it in the preview. Both policies
opened a match on one of those cases. These checks use reference
phrases only after retrieval and measure clue availability.

The candidate-generation check also compared message-level BM25,
the archived dense ranking, and reciprocal rank fusion with
`k=60`. It used the same cutoff of 240 and excluded already
displayed sources. On the eight eligible misses in the 60-question
cohort, BM25, dense and fusion covered four, two and three,
respectively. On the preceding 96-question cohort's 23 eligible
misses under this diagnostic, the corresponding counts were
seven, eight and eight. The separate BM25 and dense banks together
covered eleven of those 23. These are retrospective source-phrase
checks with zero paid calls. The two cohorts provide evidence
for complementary banks and mixed results for rank fusion.
[Reciprocal Rank Fusion](https://doi.org/10.1145/1571941.1572114)

The audit replayed 623 requests. The staged and local comparisons
used a total of 2,017,544 input tokens, including 329,728 cache hits,
and 153,421 output tokens. The upper cost was CNY 7.433421 before
cache discounts. The cumulative upper cost is CNY 351.406832, with
CNY 48.593168 remaining of CNY 400. The local scripts and receipts
are under `bench-results/groupmem-deep-bank-20261207/`. The staged
policy remains a benchmark experiment. The verified full result is
470/715.

### Preserve independent candidate ranks at a fixed cutoff

On main snapshot `fdb87e2`, this check studied whether lexical and
dense retrieval cover different evidence missed by the frozen reader.
It used message-level BM25, the archived BGE dense list, reciprocal
rank fusion, and rank interleaving. Interleaving alternates the two
rank lists, discards duplicate IDs, and applies the same cap of 240
original messages. A separate union reports joint availability
before applying that cap. All arms exclude the original IDs already
shown to the reader. Raw ranks were computed before looking at the
reference phrases.
[BEIR retrieval baselines](https://datasets-benchmarks-proceedings.neurips.cc/paper_files/paper/2021/hash/65b9eea6e1cc6bb9f0cd2a47751a186f-Abstract-round2.html)
[HYRR's hybrid-pool reranking study](https://aclanthology.org/2024.lrec-main.748/)

The offline run used 655 questions, excluded the reserved 60, and
reported the 156 recent development questions separately from the
remaining 499. The table covers earlier errors with a rare or
distinctive reference phrase somewhere in their archive. These
counts measure the availability of potential evidence.

| Subset | Eligible misses | Dense top 240 | BM25 top 240 | RRF top 240 | Interleaved top 240 | Union before capping |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Development | 31 | 10 | 11 | 11 | 11 | 15 |
| Remaining cohort | 73 | 27 | 20 | 25 | 25 | 30 |
| All | 104 | 37 | 31 | 36 | 36 | 45 |

On the remaining cohort, interleaving gained two candidate matches
and lost four relative to the dense list. The unrestricted union of
the two original banks gained three matches. At the first 26 positions
the dense, fused, and interleaved ranks found matches in ten, nine,
and eight cases respectively. The apparent gain from interleaving on
the development sample did not recur. This candidate-only comparison
made zero model API calls.

#### Add a token-level source bank

The follow-up used the locally cached Mixedbread ColBERT-style
token vectors to rank all 30,000 original messages in each domain.
Each question token matches its strongest message token. The token
index and model revision match the earlier late-interaction study.
The offline comparison reused the same 655 questions, excluded the
same original IDs, and inspected reference phrases after ranking.
It added a late-interaction rank list to the two existing banks
using fixed reciprocal rank fusion or by alternating rank lists.
[ColBERTv2](https://aclanthology.org/2022.naacl-main.272/)

| Candidate policy | Top 26 on 73 remaining misses | Top 240 on 73 remaining misses | Top 240 on all 104 misses |
| --- | ---: | ---: | ---: |
| Dense | 10 | 27 | 37 |
| Late interaction | 13 | 24 | 37 |
| Two-bank RRF | 9 | 25 | 36 |
| Three-bank RRF | 11 | 28 | 41 |
| Three-bank interleaving | 12 | 28 | 39 |

Before capping, the third bank increased the union from 30 to 31
matched cases in the remaining cohort and from 45 to 47 across all
104 eligible misses. The three-bank fused list improved by one
against the dense list on the remaining cohort. Median token-index
lookup took 71.3 ms per query, excluding encoding and index loading.
These checks made zero model API calls. The run supports keeping the
token-level retriever as an offline comparator. The small validation
difference gives insufficient evidence for wider paid evaluation of
this fusion policy.

The next distinct first-stage comparison is learned sparse indexing
on both the document and query sides. The previous SPLADE experiment
expanded the query against literal document postings. The local
preflight with the pinned SPLADE ONNX model encoded 96 Healthcare
originals and four questions. It verified that scoring the 128
retained features per original reproduced their dot products against
an independently reconstructed dense matrix. Encoding averaged
34 ms per source, a rough projection of 17 minutes for the domain.
This check measured encoding cost and verified the score calculation
without reference labels or a benchmark score.
[SPLADE v2](https://arxiv.org/abs/2109.10086)

The offline scripts and reports are under
`bench-results/groupmem-parallel-banks-20261207/`. The cumulative
upper API cost stays at CNY 351.406832, with CNY 48.593168 remaining
of CNY 400. The verified full benchmark result is 470/715.

### Apply learned sparse expansion to the entire source archive

On main snapshot `9c91971`, SPLADE++ encoded all 30,000 Healthcare
messages before query evaluation. The local index kept up to 128
weighted terms per message with an input limit of 128 tokens. The
Qdrant ONNX model was pinned at
`600ce23fd7611e71694fcf724f46778f1ad24c1c`. Full-document expansion
tests the retrieval design from SPLADE against the earlier route
that expanded only the query over literal document postings.
[SPLADE v2](https://arxiv.org/abs/2109.10086)
[Qdrant SPLADE++ model card](https://huggingface.co/Qdrant/Splade_PP_en_v1)

All six variants used the same 121 Healthcare questions outside the
reserved cohort and excluded originals already shown in the frozen
reader context. The public question files provide reference answers
and omit annotated source IDs. After freezing the rankings, the
diagnostic counted rare reference phrases in original messages as
possible evidence. Some questions require paraphrased evidence or a
chain of sources, so this diagnostic measures a subset of evidence
availability. [GroupMemBench, question construction](https://arxiv.org/html/2605.14498v2#S3.SS3)

| Candidate ranking | First 26, 18 eligible old misses | First 240, 18 eligible old misses | First 240, 53 eligible cases |
| --- | ---: | ---: | ---: |
| Message BM25 | 1 | 4 | 9 |
| BGE dense | 2 | 3 | 9 |
| SPLADE query only | 0 | 2 | 7 |
| Token-level late interaction | 4 | 6 | 17 |
| SPLADE query and documents | 3 | 7 | 18 |
| SPLADE query and documents with BGE rank fusion | 3 | 6 | 14 |

Against BGE at 240 candidates, full SPLADE added four matches among
the 18 prior misses and lost none (two-sided exact paired p = 0.125).
Manual review found two useful sources and two date coincidences in
those four. The late-interaction ranking already found the two useful
sources at positions 1 and 7, compared with 9 and 33 for SPLADE. The
one additional prior miss matched by SPLADE relative to late
interaction was a date coincidence about unrelated remediation at
position 239. This domain provides insufficient evidence to add
SPLADE to the default retrieval path or pay for a reader replay.

A separate verification checked 171,391 ranked source occurrences
and reproduced the 53 phrase-match cases by scanning the canonical
message text. The index took 18 minutes 44 seconds on the local CPU.
On a 192-source sample, length bucketing reduced encoding from 23.05
to 14.45 seconds with the full build running simultaneously. The
first 26 results stayed in the same order for all 16 local probes.
An inverted lookup over the full domain reduced median scoring from
7.858 ms to 0.513 ms on 32 questions, excluding query encoding and
sorting. All 32 retained the first 26 in order, and one changed
membership at the 240-candidate boundary.

The scripts and local results are under
`bench-results/groupmem-splade-domain-20261207/`. No model API calls
were made. The cumulative upper API cost remains CNY 351.406832, with
CNY 48.593168 of CNY 400 remaining. The verified full benchmark result
is 470/715.

### Index replies with their original discussion context

On snapshot `4a1ee63`, this experiment adapts contextual retrieval
to discussion messages. At indexing time, each reply can inherit up
to 48 words from its original parent in the same channel. The parent
must precede the reply. Candidate IDs still refer to canonical
originals. The index uses no generated summaries or benchmark
answers. A chronological control adds similarly bounded text from an
earlier message in the same channel, excluding the direct parent.
[Anthropic Contextual Retrieval](https://www.anthropic.com/research/contextual-retrieval)

The BM25 test indexed 120,000 originals in the four domains. All
arms ranked the same 655 questions outside the reserved 60, with
the original reader's already visible IDs excluded. Rank lists were
frozen before inspecting reference phrases. The earlier token-level
late-interaction ranking provides a stronger comparator.

| Ranking | First 26, 104 eligible old misses | First 240, 104 eligible old misses | First 26, 73 old misses outside development |
| --- | ---: | ---: | ---: |
| Original text BM25 | 8 | 31 | 5 |
| With channel and role | 8 | 33 | 5 |
| With chronological context | 9 | 30 | 7 |
| With reply-parent context | 13 | 33 | 9 |
| Archived BGE dense | 14 | 37 | 10 |
| Archived token-level late interaction | 18 | 37 | 13 |

On the 73-case comparison, reply-based BM25 added five matches and
lost one relative to original-text BM25 at 26 candidates (two-sided
exact paired p = 0.219). Reply-based BM25 reached five old misses
absent from the first 26 late-interaction candidates across both
cohorts. Manual review identified relevant sources in those five.
One proposal discussed the requested policy without confirming
adoption. In the Finance integration-testing case, the parent names
the revision and the reply identifies the additional requirements.
Both originals are needed to attribute the requirements to the right
revision. These checks measure the sources the later reader could open.

The dense follow-up reused the pinned BGE encoder and original
vectors. It appended the parent excerpt after the original text
when at least eight of the 112 input tokens remained. This re-encoded
67,844 originals and reused the other 52,156 vectors. Both hybrid
arms used the same reciprocal rank fusion. The control combined
original-text BM25 with the original BGE vectors. The contextual
arm combined the two indexes with reply-parent context.

| Ranking | First 26, 104 eligible old misses | First 240, 104 eligible old misses | First 26, 73 old misses outside development |
| --- | ---: | ---: | ---: |
| Matched BGE dense | 11 | 35 | 8 |
| BGE dense with reply context | 12 | 34 | 9 |
| Matched hybrid | 12 | 36 | 8 |
| Hybrid with reply context | 12 | 38 | 9 |
| Archived token-level late interaction | 18 | 37 | 13 |

The contextual hybrid added two and lost two matches at 26 on the
104 old misses. At 240 it added six and lost four (two-sided exact
paired p = 0.754). The verified original parent provides a useful
lead for some lexical misses. The results support further testing of
reply-parent BM25 as a separate source of candidates. They provide
insufficient evidence to replace the dense or hybrid indexes or to pay
for an end-to-end replay of the contextual hybrid.

The code and source checks are in
`examples/groupmem_contextual_retrieval.py` and
`tests/test_groupmem_contextual_retrieval.py`. The full rankings,
manual source review, and build records are under
`bench-results/groupmem-contextual-index-20261207/`. This comparison
made zero model API calls. The upper API cost remains CNY 351.406832
with CNY 48.593168 of CNY 400 remaining. The verified full benchmark
result is 470/715.

### Fresh full replay of December 8 main

The replay used a clean `52e2c3d` snapshot and all 715 public questions
from GroupMemBench `461f00c`. It rebuilt the selective-original-read
preview lists from the same frozen channel-day and hybrid-span inputs.
All 715 lists reproduced the historical source IDs, excerpt offsets,
and token counts. The reply-context index remains an optional experiment.
Selection, answering, and judging ran anew on every case with
`deepseek-v4-flash-0731`, using the previous prompts and evidence ceilings.

| Question type | Previous full result | Fresh main replay |
| --- | ---: | ---: |
| Temporal | 131/162 | 124/162 |
| Multi-hop | 125/182 | 131/182 |
| User implicit | 37/49 | 35/49 |
| Term ambiguity | 57/106 | 55/106 |
| Knowledge update | 57/107 | 55/107 |
| Abstention | 63/109 | 69/109 |
| All | 470/715 (65.73%) | 469/715 (65.59%) |

Fifty-one previous errors became correct and 52 previous correct
answers became errors (two-sided exact paired p = 1.000). The
reader averaged 5,621.5 evidence tokens and opened 9.93 originals
or reply neighbors per case. The fresh run is 103 correct answers
short of 80%. The historical full result remains the higher score.

The audit replayed 2,168 model responses, including 23 answer
retries. It rebuilt the decisions on which originals to open and
checked 71,574 preview offsets and 7,098 opened original messages.
All 715 verdicts and every settled request were reconciled.

The run used 9,025,327 input and 1,221,186 output tokens. The upper
cost was CNY 38.066655 at the applicable peak rates before discounts.
The cumulative upper cost is CNY 389.473487. At the later CNY 450
project cap this leaves CNY 60.526513. The protocol, case results, and
usage ledger are under `bench-results/groupmem-main-52e2c3d-full-20261208/`.
[Model Studio pricing](https://help.aliyun.com/zh/model-studio/model-pricing#deepseek)

### Full replay with question interpretation

The December 10 candidate at `facf7c7` starts from main `64f7889`. It
keeps the selective original reader and lets a separate call identify
what the question asks for before the reader answers. The interpretation
sees only the question. When its output passes validation, the reader
receives the note and the original evidence in its existing order. This
was the strongest candidate before the full run because the two
disjoint paired pilots improved from 88/140 to 93/140 with fixed
evidence.

The full run fixed the 715 public questions at GroupMemBench `461f00c`
and used `deepseek-v4-flash-0731` for interpretation, source selection,
answering, and judging. The preview lists matched the historical input
on all 715 questions. All source choices, answers, and verdicts were
generated anew. The answer step kept its 8,192-token output limit and
retried empty or truncated answers.

| Question type | Best archived full run | Fresh December 8 replay | December 10 candidate |
| --- | ---: | ---: | ---: |
| Temporal | 131/162 | 124/162 | 132/162 |
| Multi-hop | 125/182 | 131/182 | 126/182 |
| User implicit | 37/49 | 35/49 | 35/49 |
| Term ambiguity | 57/106 | 55/106 | 51/106 |
| Knowledge update | 57/107 | 55/107 | 44/107 |
| Abstention | 63/109 | 69/109 | 73/109 |
| All | 470/715 (65.73%) | 469/715 (65.59%) | 461/715 (64.48%) |

Against the best archived result, 52 answers improved and 61 regressed
(two-sided exact paired p = 0.452). Against the fresh baseline, 50
improved and 58 regressed (p = 0.501). On the 575 questions outside the
two interpretation pilots, the candidate scored 369/575, versus
373/575 and 377/575 for the two baselines. Source selection ran
independently, so these comparisons measure the complete candidate.
The candidate remains an experiment. The selective original reader
retains the best recorded full score.

The candidate produced 603 valid interpretation notes. The offline
audit reconstructed 3,040 model replies, including 41 answer retries,
and verified 71,574 preview offsets, 7,074 opened originals, all
715 verdicts, and every request in the cost ledger.

The run cost at most CNY 21.664386 according to the token ledger. The reconciled
project upper cost was CNY 561.656000, leaving CNY 38.344000 of the
CNY 600 cap. The frozen full-run budget also reserves the maximum cost
of the concurrent Codex diagnostic. The reconciliation uses the
diagnostic's settled ledger.

The full-run protocol, per-case answers, request receipts, and cost
ledger live under `bench-results/groupmem-best-full-20261210/`. The
runner expects the local benchmark assets from the December 8 full
replay, including its preview lists, tokenizer, source data, and judge
prompts. It verifies the pinned commit and input hashes. From
`facf7c7`, the saved run can be replayed without a credential.

```sh
python -m examples.groupmem_best_full \
  --assets bench-results \
  --output bench-results/groupmem-best-full-20261210 \
  --budget-ledger bench-results/groupmem-best-full-20261210/budget-reservation.json \
  --audit
```

### Separate changes in reading from changes in evidence

The two full replays used the same preview inputs and independently
selected their source messages. On all 107 knowledge-update questions,
55 were correct in the December 8 run and 44 in the question-interpretation
run. Fifteen changed from correct to incorrect and four changed in the
other direction.

The evidence audit used rare answer phrases after both runs were frozen.
Among the 15 regressions, eight reader contexts contained a matching
phrase in both runs. One contained a match only in the original run.
The median overlap was ten opened original messages. One new answer
explicitly said that the evidence was insufficient. These counts measure
literal clues and explicit answer phrasing. A clue can establish only
part of an answer. The fixed-evidence replay below holds the original
messages constant when it compares the readers.

Seed 12102026 drew 72 questions from the four domains before consulting
earlier verdicts. It excluded both question-interpretation development
cohorts and the reserved 60 questions. All arms used
`deepseek-v4-flash-0731` for new answers and judging. The note arm reused
the candidate's question-only interpretation with the December 8 reader
context. The source-claim arm resolved the same displayed text to original
message bodies and elicited a claim with quotes for its current support,
working plan, earlier state, or open issue. It reused the plain answer
when the packet could not be validated. These checks verified source
identity and exact wording. The model supplied the semantic roles.
[Evidence chains and source grounding](https://arxiv.org/html/2609.23465v2#S3)

| Reader | All | Knowledge update | Abstention | Multi-hop |
| --- | ---: | ---: | ---: | ---: |
| Fresh ordinary reader | 41/72 | 22/42 | 13/20 | 6/10 |
| With question interpretation | 40/72 | 20/42 | 13/20 | 7/10 |
| Answer with source-backed claim and state | 44/72 | 21/42 | 16/20 | 7/10 |

Question interpretation corrected one and regressed three updates
against the plain arm. This fixed-evidence comparison supports a small
reading effect on this subset and leaves the larger full-run drop
unexplained. The source-claim reader corrected six and regressed three
overall (exact paired p = 0.508). All three regressions were update
questions. In one case, the reader accurately quoted a binary QA gate
and a separate earlier evidence-pack template, then described the gate
as a replacement for the pack. Exact citations alone did not establish
that the two records tracked the same decision.

The source-claim arm returned 63 valid packets and reused the plain
answer on nine cases. The experiment required five or more net gains
and no net abstention loss to advance to a new cohort. It gained three
and remains experimental. The audit reconstructed all 421 calls, at an
upper cost of CNY 10.014603. Cumulative upper cost is CNY 571.670603,
leaving CNY 28.329397 of the CNY 600 cap. The full score stays at
470/715 for the strongest archived run.

From the isolated checkout at `bb2402f`, audit the local artifacts
without making model requests:

```sh
python -m examples.groupmem_source_claims_trial \
  --assets bench-results \
  --output bench-results/groupmem-source-claims-20261210 \
  --audit
```

### Keep full topics available for decision evidence

The topic-time experiment uses 36 query anchors, clusters their
timestamps within the same channel and topic, and reopens original
messages around dense anchor groups. The radius is 12 hours, the
minimum anchor density is greater than 0.25 per hour, and the time
span has a two-hour floor. The experiment adapts the evidence discovery
part of T-Mem. It uses local BGE message vectors in both arms and
holds the number of returned originals constant.
[T-Mem evidence discovery and fixed-budget comparison](https://arxiv.org/html/2610.12874v1#S4.SS2)

The replay covered 655 public GroupMemBench questions outside the reserved
60. It excludes every message already shown in the ordinary evidence.
With previously opened originals among the anchors, the mean full-topic
candidate count was 1,758.7. The time filter reduced it to 360.7.
Reference phrases were consulted after the candidate rankings were
saved. Of 68 prior misses with a rare searchable phrase outside the
original evidence, 51 had a matching source somewhere in the full
topics and 21 had one within the selected windows.

| Source search over these 68 cases | A match in the first 26 | A match in the first 36 |
| --- | ---: | ---: |
| Global BGE search | 2 | 3 |
| Same full topics and BGE ranking | 5 | 10 |
| Same topics restricted to the time windows | 4 | 4 |
| Global BGE interleaved with the time windows | 1 | 5 |

For knowledge updates alone, the full topics contained a matching original
on 19 of 22 cases, and the time windows contained one on seven. Additional
ranking work is needed within the broader pool. A follow-up scored
original clauses by query overlap and term rarity within their topic.
At depth 36, it covered four of the 68 cases on its own. Interleaving it
with topic-dense ranking also covered four, gaining one and losing seven
against topic-dense ranking. The comparison measures availability of
literal reference phrases. It leaves question answering untested.

The depth diagnostic recovered matching originals on 21 of the 68
cases in the first 100 and 27 in the first 240. The first depth
reconstruction changed the query batches, which changed the rankings of
the quantized encoder. The reported rerun reproduces the original
first-36 order for all 68 cases using the complete query batches.
A local MiniLM cross-encoder reranked the same first 100 originals.
Both its first 36 and the interleave with dense covered 13 cases.
The interleave gained five cases and lost two. This fell short of the
predeclared five-net-gain threshold for a reader trial. All three
rerank conditions used the same full-topic candidate bank.

The protocols, candidate IDs, original clause offsets, and reranking
audit are under
`bench-results/groupmem-topic-time-20261210/` and
`bench-results/groupmem-topic-clauses-20261210/`. These checks used local
inference and added zero API cost. The reconciled remaining project
budget is CNY 28.329397.

### Rank original messages by locally highlighted evidence

The replay gives both local ModernBERT checkpoints the same 100
topic-dense originals on each of the 68 evidence-gap questions. GTE
scores relevance across the complete question and message pair.
VerbatimRAG scores original tokens and maps them to exact source
offsets. It ranks a message by its highest surviving span score.
The local inference loads pinned checkpoints and uses their native
model classes. Question tokens and rendered message headings are
excluded from the returned body excerpts.
[GTE reranker](https://huggingface.co/Alibaba-NLP/gte-reranker-modernbert-base)
[VerbatimRAG extractor](https://huggingface.co/KRLabsOrg/verbatim-rag-modern-bert-v2)

| Ranking at 36 originals | Questions with a matching original out of 68 |
| --- | ---: |
| Original topic-dense order | 10 |
| Topic dense interleaved with MiniLM | 13 |
| GTE | 14 |
| Topic dense interleaved with GTE | 13 |
| VerbatimRAG | 19 |
| Topic dense interleaved with VerbatimRAG | 18 |

The VerbatimRAG interleave gained six and lost one versus the MiniLM
interleave (exact paired p = 0.125). Thirteen of the 18 cases displayed
the searchable phrase in an extracted span itself. The ranker passed
the five-net-gain threshold for an independent answering trial.
The retrieval audit is retrospective and made zero hosted calls.

The live replay sampled 48 separate questions before reading verdicts.
It excluded the retrospective 68, the reserved cohort, and the named
candidate-verification and source-claim cohorts. The two rerank arms
shared each question's 100-candidate bank and retained every ordinary
reader passage in its original order. They could append up to ten
complete originals and 1,600 source tokens. The answerer and judge
both used `deepseek-v4-flash-0731`.

| Reader | Correct | Knowledge update | Multi-hop | Abstention |
| --- | ---: | ---: | ---: | ---: |
| Fresh ordinary reader | 27/48 | 8/12 | 5/12 | 6/8 |
| Add originals ranked with MiniLM | 30/48 | 8/12 | 6/12 | 7/8 |
| Add originals ranked with VerbatimRAG | 26/48 | 8/12 | 5/12 | 5/8 |

The added contexts differed across both rerank arms on all 48 cases.
VerbatimRAG corrected one and regressed five relative to MiniLM
(exact paired p = 0.219). Eighteen of the 48 cases had a searchable
reference phrase in the corpus, and the ordinary reader context
already provided one for 16 of them. Neither supplement added a
new matching phrase on those 48 cases. This cohort therefore gives
limited information about the effect of adding new answer-bearing
originals. Applying the same final packing rule to the retrospective
68 exposed a new phrase on five cases with MiniLM and ten with
VerbatimRAG. Packing the VerbatimRAG excerpts alone covered eight.

The full-context arm used a mean of zero added tokens. The MiniLM
and VerbatimRAG arms added 1,166 and 1,177 tokens, respectively.
The audit reconstructed all 272 responses. The answering trial cost
at most CNY 4.834557, bringing the project upper cost to CNY 591.370853
and leaving CNY 8.629147. The result keeps the new ranker in the
experiment branch. The highest verified full run remains 470/715.
The local model files, ranked source receipts, and reader replay are
under `bench-results/groupmem-local-evidence-20261210/`.

### Full replay with local MiniLM supplementation

The candidate at `8f4c831` retains the selective original reader. It
uses fresh opened source IDs and question matches to locate dense
discussion windows, ranks the corresponding original sources with BGE,
then interleaves those results with a local MiniLM rerank. It preserves
the complete ordinary reader evidence and can add up to ten previously
unseen originals within 1,600 additional tokens. The earlier 48-case
paired trial selected this candidate after a 30/48 versus 27/48 result.

The replay used all 715 public questions at GroupMemBench `461f00c`.
The question-only preview files matched the highest prior replay.
Source selection, answering and grading ran anew with
`deepseek-v4-flash-0731`. The answer cap was 8,192 tokens, with one
retry for incomplete answers. Reference answers entered only the grader
and the post-run diagnostics.

| Question type | Best prior replay | Fresh December 8 replay | Local MiniLM supplement |
| --- | ---: | ---: | ---: |
| Temporal | 131/162 | 124/162 | 129/162 |
| Multi-hop | 125/182 | 131/182 | 128/182 |
| User implicit | 37/49 | 35/49 | 35/49 |
| Term ambiguity | 57/106 | 55/106 | 62/106 |
| Knowledge update | 57/107 | 55/107 | 55/107 |
| Abstention | 63/109 | 69/109 | 66/109 |
| All | 470/715 (65.73%) | 469/715 (65.59%) | 475/715 (66.43%) |

Against the best prior replay, 55 errors became correct and 50
correct answers became errors (two-sided exact paired p = 0.696).
Against the fresh December 8 replay, 55 improved and 49 regressed
(p = 0.624). Excluding the 48 cases used to choose the policy, the
new run scored 450/667 against 443/667 and 440/667, respectively.
The new run sets the highest observed full score among these replays.
The paired differences leave the underlying improvement uncertain.
The candidate remains experimental and is 97 correct answers short
of 80%.

The supplement added a mean of 9.86 originals and 1,208.1 evidence
tokens per question. Among 297 questions with a searchable reference
phrase, the supplement introduced a previously unseen phrase on 13.
Seven of those were wrong in the fresh December 8 replay, and the
candidate answered two of the seven correctly. Literal phrase coverage
measures exposure and allows other kinds of source support.

The offline audit reconstructed 2,168 successful model responses,
including 23 answer retries, and checked 71,574 preview offsets, 7,038
opened originals and all 715 verdicts. Counting all
provider usage at peak rates before discounts puts the run at
CNY 40.790061 and the project at a cumulative upper bound of
CNY 632.160914, leaving CNY 17.839086 under the CNY 650 cap.
[Model Studio pricing](https://help.aliyun.com/zh/model-studio/model-pricing#deepseek)

The sealed protocol, per-case source receipts, answers, exact paired
comparison, literal evidence analysis and usage ledger
are under `bench-results/groupmem-minilm-full-20261210/`. With the
local benchmark assets available, an offline audit at the experiment
commit reconstructs the run without a credential.

```sh
python -m examples.groupmem_minilm_full \
  --assets bench-results \
  --output bench-results/groupmem-minilm-full-20261210/full \
  --budget-ledger bench-results/groupmem-local-evidence-20261210/answer/paired/audit.json \
  --audit
```

### Follow declared revisions and corroborated source vocabulary

An offline replay kept the entire reader context from the
475/715 MiniLM run and considered up to 100 additional source IDs
per route. The final evidence could gain up to ten originals and
1,600 tokens. The replay used question text, original transcripts,
and the original IDs already opened by the frozen reader.
Reference phrases were checked only after the candidate and
reader contexts were sealed.

The phase route links a phase labeled as a revision to its earlier
counterpart in the same channel and topic. It uses the exact
phase label in a question when available, or support from the
opened messages. A linked phase supplies original messages and
keeps their own author and timestamp. Fourteen phase families
qualified. They routed 16 questions, including four knowledge
updates. On the six prior errors in this subset, the revision bank
found two previously unseen matching phrases among 100 originals.
Neither phrase reached the final evidence. The same-topic control
found one at 100 and delivered none.
[Temporal Evidence Forests](https://arxiv.org/abs/2610.12874)

The vocabulary route uses terms shared by at least two authors
among the opened originals that overlap with the question. It
searches with the question and those terms and optionally alternates
its ranks with direct lexical search. At least one shared term was
available for 647 of the 715 questions.

| Search route | New phrase in the first 100 on the 240 prior errors | New phrase in the final reader on the same 240 errors |
| --- | ---: | ---: |
| Direct lexical search | 8 | 0 |
| Expand with corroborated terms | 9 | 2 |
| Alternate the two rankings | 10 | 1 |

These counts describe literal clues available for an answer. The
routes made zero model API calls and remain offline experiments.
The highest verified answer score remains 475/715. Sealed inputs
and audits are in `bench-results/groupmem-phase-revisions-20261210/`
and `bench-results/groupmem-source-feedback-20261210/`. Use
`python -m examples.groupmem_evidence_routes_trial` with `phases`
or `feedback`, then `prepare` or `audit`, and pass `--assets`,
`--dataset-dir`, and `--output`.

### Read the same original-source bank directly or through separate windows

This pilot kept the frozen MiniLM context and opened complete
original messages from the archived contextual-hybrid ranking.
It excluded source IDs already visible to the baseline reader.
The direct arm added the entire bank. The windowed arm scanned
the same bank in source windows of up to 5,600 tokens. Each
scan could nominate four messages with exact body quotes.
Only in-window IDs and verbatim body quotes qualified. The final
reader reopened those originals with the original author, time,
and scope, under a 2,800-token addition cap. The ordinary reader,
direct reader, window selector, and grader used `deepseek-v4-flash-0731`.
[Recursive Language Models](https://arxiv.org/abs/2512.24601)

Seed 12103133 selected four questions per category, excluding
the reserved set and the three preceding study cohorts. Eight
separate diagnostic cases had a literal clue in the wide bank
and absent from the ordinary reader. Reference phrases selected
these diagnostic cases after the source rankings were frozen.
The experiment kept the diagnostic results apart from the
stratified sample.

| Cohort | Ordinary | Direct wide | Windowed selection |
| --- | ---: | ---: | ---: |
| Stratified sample | 16/24 | 17/24 | 15/24 |
| Evidence-present diagnostic | 0/8 | 2/8 | 1/8 |

On the stratified sample the direct reader rescued two cases and
regressed one relative to ordinary reads (two-sided exact paired
p = 1.000). The windowed reader rescued one and regressed three
relative to direct reading (p = 0.625). It kept a source with
the literal clue on three of the eight diagnostic cases. The
direct and windowed answerers received 19,794.8 and 1,218.6
additional tokens on average, respectively. The window scans
also consumed the full additional source bank.

The audit reconstructed all 296 successful responses and 32
paired verdicts. Peak-price usage without discounts was
CNY 7.103220, bringing cumulative upper cost to CNY 656.800088
and leaving CNY 43.199912 under the CNY 700 goal cap. The run
remains on the current experiment branch and the best verified
full answer score remains 475/715. Records are under
`bench-results/groupmem-window-reader-20261210/`.

### Score linked original messages jointly

The experiment builds one candidate bank from archived contextual
hybrid retrieval, lexical retrieval and validated neighboring
sources. It makes source pairs using replies, shared document links,
or nearby turns in the same discussion that match different terms
from the question. A shared reference can occur in at most 32
original messages. In the unrestricted Finance trial, 2,515 of
2,518 shared-reference pairs used links with more than 32 mentions.
The bounded policy treats these common links as weak connections.
[SHREK](https://arxiv.org/abs/2611.35414)

Both pair rankers take the same bank and pairs. The control scores
the two source excerpts independently with the pinned MiniLM.
The joint ranker also scores both excerpts together in both orders.
Both pack up to three complete pairs, backfill from the same
individual ranking, and preserve the MiniLM reader's full evidence.
The additions are limited to ten originals and 1,600 tokens.
The offline audit covered 269 available knowledge-update and
multi-hop questions. The two rankers selected different original
sets on 223. None of the 7,742 joint excerpt pairs exceeded the
reranker token cap. Among 97 errors from the frozen run, the
independent and joint rankers exposed a new literal clue on two
and three questions, respectively. Flat packing exposed one on
four. The candidate bank contained new clues on nine.

Seed 12106339 selected 40 questions with different source sets
by category, excluding recent pilot and reserved cases. The three
contexts used fresh answers and judgments from
`deepseek-v4-flash-0731`.

| Question type | Fresh ordinary | Independent scoring | Joint scoring |
| --- | ---: | ---: | ---: |
| Multi-hop | 21/28 | 21/28 | 22/28 |
| Knowledge update | 7/12 | 5/12 | 7/12 |
| All | 28/40 | 26/40 | 29/40 |

The joint ranker rescued four and regressed one against independent
scoring (two-sided exact paired p = 0.375). It rescued two and
regressed one against a fresh ordinary read. Joint and independent
scoring added 1,014.5 and 1,036.9 evidence tokens on average.
The audit replayed 215 model responses. Cost reached at most
CNY 4.028514 at peak rates without discounts. Cumulative upper cost
was CNY 660.828602, with CNY 89.171398 remaining under CNY 750.
The results are under `bench-results/groupmem-joint-pairs-20261210-filtered/`.
The route remains experimental. The verified full score is 475/715.

### Compare a stronger local encoder over the complete Technology archive

This offline comparison searches all 30,000 Technology messages
for all 213 questions from the pinned release. The experimental
encoder uses the MLX Community 4-bit Qwen3-Embedding-0.6B
conversion at `6c3ae70`. It uses a retrieval instruction on queries
and normalized last-token vectors. Original BGE and Qwen receive
the same channel, role, and source text, clipped to the original
112-token BGE input span. The additional contextual BGE control
uses its existing reply-augmented vectors. The mixed arm alternates
original BGE and Qwen ranks. All rankers exclude originals already
visible to the frozen MiniLM reader. Answer references enter
only the post-ranking checks.
[Qwen3-Embedding-0.6B](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B)
[Pinned local conversion](https://huggingface.co/mlx-community/Qwen3-Embedding-0.6B-4bit-DWQ/tree/6c3ae70858513f1a78e9cdca3cae330d9075cd2a)

Among 75 prior errors, 18 had a searchable archive phrase absent
from the frozen reader. Fifteen of those also lacked a matching
original in the old preview list.

| Candidate policy | First 26 | First 100 | First 240 | Added reader evidence |
| --- | ---: | ---: | ---: | ---: |
| Original BGE | 1/18 | 5/18 | 6/18 | 0/18 |
| Reply-context BGE | 1/18 | 5/18 | 5/18 | 0/18 |
| Qwen3 | 0/18 | 3/18 | 6/18 | 0/18 |
| Original BGE and Qwen3 interleaved | 0/18 | 4/18 | 6/18 | 0/18 |

At depth 240, original BGE and Qwen3 hit the same six questions.
Among the 15 misses outside the original preview, both hit the
same four. The reader check preserved all frozen evidence and
allowed up to ten complete messages within 1,600 additional
tokens. Twelve of the 18 questions had a reference phrase inside
at least one clipped input. The remaining six had the phrase
only in original text beyond that input span.

Local source embedding took 1,797 seconds for 2.64 million
tokens. The audit verified source and query checksums, original
row order, per-shard vector hashes, and final source packet
hashes. The experiment made zero hosted model calls.
The reproducible stages are `groupmem_qwen_dense_trial prepare`,
`groupmem_qwen_embeddings encode`, and
`groupmem_qwen_dense_trial ranks` and `audit` under
`bench-results/groupmem-qwen-dense-20261210/technology/`.

### Index BGE continuation spans

The four-domain offline comparison covers all 715 pinned questions
and 120,000 original messages. It keeps the original 112-token BGE
vector for each message and embeds only the remaining text in windows
with a 24-token overlap. A message receives the maximum similarity
of its leading vector and its continuation vectors, so it occupies
one position in the ranking. The comparison preserves the frozen
reader context and applies the same ten-source and 1,600-token
budget to additions in both arms. Reference phrases enter only the
audit after ranking and reader selection.
[Passage max scoring](https://arxiv.org/abs/1903.10972)

| Domain | Questions searched | Messages with continuations | New vectors | Prior misses with a searchable new phrase |
| --- | ---: | ---: | ---: | ---: |
| Technology | 213 | 14,423 | 14,690 | 18 |
| Finance | 214 | 13,004 | 13,250 | 14 |
| Healthcare | 130 | 11 | 11 | 14 |
| Manufacturing | 158 | 17 | 17 | 22 |
| All | 715 | 27,455 | 27,968 | 68 |

| Phrase appears within | Leading vectors | Leading and continuation vectors |
| --- | ---: | ---: |
| First 10 ranked originals | 1/68 | 1/68 |
| First 26 ranked originals | 3/68 | 2/68 |
| First 100 ranked originals | 13/68 | 14/68 |
| First 240 ranked originals | 22/68 | 23/68 |
| Added reader evidence | 1/68 | 1/68 |

The shared reader hit came from Manufacturing. Sending only the exact
winning span for each new source also covered 1/68. Seven questions
had the reference phrase only beyond the original truncation point.
Their top-240 coverage rose from 3/7 to 4/7, while reader coverage
stayed at 0/7. The audit checks a detectable phrase and does not
measure answer accuracy or all forms of source support.

Encoding the 27,968 continuation vectors took about 118 seconds
locally. The experiment made zero hosted calls. The stages are
`groupmem_bge_segments_trial index`, `ranks`, and `audit`.
The per-domain manifests and sealed reader packets are under
`bench-results/groupmem-bge-segments-20261210/`.
The continuation policy remains experimental.

### Compare candidate depth and reader coverage

The offline replay preserves all evidence from the 475/715 run and
adds up to ten previously unseen originals and 1,600 tokens. The
narrow and wide arms fuse BGE and distinct-term BM25 rankings over
the first 26 and 240 complete BGE candidates, respectively. The
coverage arm starts from the same wide ranking and discounts
question terms already covered by the preserved evidence and
accepted additions. A message consumes coverage only when it fits.
Reference phrases are checked after all packets are sealed.
[Explicit query aspect coverage](https://terrierteam.dcs.gla.ac.uk/publications/santos2012irj.pdf)

| Added evidence policy | Literal matches over all 715 | Matches on prior misses with a new searchable clue | Mean added tokens |
| --- | ---: | ---: | ---: |
| First 26 original BGE candidates | 5 | 1/68 | 1,178.7 |
| Sparse and dense fusion over 26 | 7 | 1/68 | 1,201.4 |
| Sparse and dense fusion over 240 | 6 | 1/68 | 1,189.3 |
| Wide fusion with coverage | 6 | 1/68 | 1,190.0 |

Twenty-three of the 68 prior misses had a searchable reference
phrase in the 240-source bank. Every policy delivered the same one
of those clues. The audit verifies the presence of a literal phrase
in a delivered source and leaves answer accuracy unmeasured.
This replay made no hosted model calls.

A separate retrospective check ran the pinned MiniLM model on the
23 misses with a match inside the wide bank. The narrow packet
delivered a reference phrase on 2/23 and the wide packet on 7/23.
The wide packet gained six and lost one (two-sided exact paired
p = 0.125). Coverage-based selection also delivered matches on
7/23. At a shortlist of 80, plain BGE retained the matching source
for four of the seven wide MiniLM hits, and sparse fusion retained
three. These checks use prior misses with known searchable phrases.
Several matches supply only part of the needed evidence.

For the pinned DeepSeek tokenizer, the packer caches token counts
between the isolated numeric passage labels. It uses the original
counter when the tokenizer archive changes. The audit used the
original counter to check the token budget and reconstructed all
2,860 packets. Four-domain timing on the same sampled 32 questions
produced identical selected messages, packet hashes, and token
counts for both counters. The four-arm packing loop took 34.05
seconds with whole-context counting and 0.97 seconds with cached
counting. The timing covers only local evidence packing.

Run `examples.groupmem_reader_coverage_trial pack` and then
`audit` with `--reranker sparse`, the continuation ranking directory,
and the same benchmark inputs. Records are under
`bench-results/groupmem-reader-sparse-20261210/`.

### Reanswer with 100 or 240 candidates reranked by MiniLM

Seed 2026121041 selected 16 questions per domain, stratified across all
six question types. The selection excludes the retrospective diagnostic,
the reserved 60 questions, and five specified prior pilot rosters.
Reference answers and previous verdicts do not select the sample.
Each arm starts from the complete saved context of the 475/715 run.
Both active arms use the same pinned MiniLM scores and may add ten
original messages and 1,600 tokens. One ranks the first 100 complete
BGE candidates and the other ranks the first 240. The ordinary arm
reanswers the saved context without an addition. All answers and
judgments use the same `deepseek-v4-flash-0731` prompts and retry handling.

| Question type | Fresh ordinary | MiniLM over 100 | MiniLM over 240 |
| --- | ---: | ---: | ---: |
| Multi-hop | 11/16 | 12/16 | 13/16 |
| Knowledge update | 8/16 | 9/16 | 6/16 |
| Temporal | 11/12 | 11/12 | 11/12 |
| Term ambiguity | 4/8 | 5/8 | 5/8 |
| Abstention | 5/8 | 6/8 | 6/8 |
| User implicit | 3/4 | 3/4 | 3/4 |
| All | 42/64 | 46/64 | 44/64 |

The 240-candidate arm changed the added evidence on 63 questions.
It rescued two and regressed four against the 100-candidate arm
(two-sided exact paired p = 0.688). Against the fresh ordinary arm,
it rescued six and regressed four (p = 0.754). In the 16
knowledge-update cases, the deeper arm lost three against the
100-candidate arm and rescued none. A reviewed Finance regression
answered a different handling instruction from the same channel.
The active arms added means of 1,166.8 and 1,172.3 tokens.

Thirty of the 64 questions had a matchable archive phrase. Fourteen
lacked that phrase in the saved starting context. The complete
240-candidate bank exposed a matching original on two of those
14 cases. Neither active packet delivered a newly matched phrase.
The sample supports retaining the deeper ranker as an experiment.

The audit reconstructed 353 model responses and reconciled all
requests. The cost upper bound before cache discounts was
CNY 6.635367. The cumulative upper cost is CNY 667.463969, leaving
CNY 82.536031 under the CNY 750 cap. The full recorded score remains
475/715. Local manifests, packets, results, and cost records are
under `bench-results/groupmem-reader-depth-holdout-20261210/`.
Use `examples.groupmem_reader_depth_pilot` with `seal`, `preflight`,
`live`, or `audit`.
[Model Studio pricing](https://help.aliyun.com/zh/model-studio/model-pricing#deepseek)

### Route complete chronological windows within a channel

In the saved 475/715 reader, 68 prior misses have a searchable archive
phrase absent from the reader context. Of those, 58 have a matching
source in at least one channel already represented in that context.
The highest-ranked channel by query overlap contains a matching
source on 47/68. Its median size is 296,706 tokens when complete
originals are rendered with author, channel, date, and phase.
The smallest complete channel in the four domains requires more than
131,072 tokens.

A separate offline index divided the four archives into 3,383
chronological windows targeting 3,900 tokens each. It ranked windows
using lexical scores, their high dense-ranked original messages,
or both. All 715 question rankings were sealed before consulting
reference phrases. The comparison on the 68 earlier misses applied
the same 16,384 additional-token ceiling and verified actual token
counts after packing.

| Input added to the saved context | Cases with a new phrase | Mean added tokens |
| --- | ---: | ---: |
| Full originals from the first 240 BGE candidates | 15/68 | 16,358.1 |
| Full chronological windows ranked by dense and lexical scores | 12/68 | 15,776.4 |

The window arm gained seven matches and lost ten against direct
originals (two-sided exact paired p = 0.629). Reserving space for one
window from the top two channels and filling the remaining budget
with ranked originals covered 16/68, gaining three and losing two
against direct originals. Reserving two windows covered 14/68.
These observations measure candidate evidence for existing errors.
The channel and window comparisons made no answer or judge calls. The source-channel and window manifests
are under `bench-results/groupmem-channel-scope-20261210/` and
`bench-results/groupmem-channel-windows-20261210/`.

### Compare an actual reply parent with an equally sized search result

The pilot selected 36 cases from 240 that met a question-and-source
rule across four domains. A reply had to enter the first 26
contextual BM25 candidates after falling outside the first 26
original BM25 and original hybrid candidates. Its earlier same-channel
parent had to add a distinctive question term missing from the reply.
The original reader had seen neither message.
The sample excluded the reserved 60, the two earlier retrieval
development cohorts, and the five manually reviewed examples.
Preparation used no stored answer or verdict to select cases.

Both arms kept the complete fresh-main evidence and appended the
same original reply with its reply-to ID. One arm added its actual
parent. The control added a ranked earlier original in
the same channel. Per-case added evidence differed by at most 24
tokens. The actual-parent and control arms averaged 216.5 and 218.8
additional tokens respectively. Both used the frozen DeepSeek
answerer and judge.

| Question type | Fresh main | Reply with ranked original | Reply with actual parent |
| --- | ---: | ---: | ---: |
| Multi-hop | 4/12 | 4/12 | 4/12 |
| Knowledge update | 6/12 | 7/12 | 7/12 |
| Term ambiguity | 3/12 | 6/12 | 5/12 |
| All | 13/36 | 17/36 | 16/36 |

The actual parent added zero correct answers and lost one relative
to the matched active control (two-sided exact paired p = 1.000).
Both active arms improved on the archived answers in this selected
sample. They shared the new reply and the extra reading budget,
so this trial leaves the reply selection effect for a separate
matched test. Adding the parent by default remains unsupported.

The audit reconstructed all 36 evidence pairs and replayed 72 answer
calls and 62 judge calls. Exact duplicate answers reused their existing
verdicts. The pilot cost at most CNY 2.110350. Total upper cost is
CNY 391.583837, leaving CNY 58.416163 of CNY 450. Artifacts are under
`bench-results/groupmem-reply-parent-pair-20261208/`.

### Compare one contextual reply with one ordinary search result

The follow-up drew a fresh 72-case sample from 227 eligible cases
using seed 121221. It excluded the parent pilot, the reserved 60,
and the earlier development and manual-review cases. An eligible
reply was in the first 26 contextual BM25 hits and outside the first
26 original BM25 and original hybrid hits. Its earlier reply parent
contributed a distinctive question term missing from the reply body.
The reply and its parent were absent from the fresh reader's visible sources.
Selection used the question and source data before observing answers
or correctness.

Both arms preserved the fresh main context and appended one original.
The control used the earliest suitable original among the first 20
ordinary hybrid hits. The contextual arm used the selected reply.
Both messages used the same rendering. The added evidence differed
by at most 18 tokens per pair and averaged 104.1 tokens in the
control and 100.4 in the contextual arm. The answerer and judge
remained `deepseek-v4-flash-0731`.

| Question type | Fresh main | Ordinary hybrid hit | Contextual reply |
| --- | ---: | ---: | ---: |
| Multi-hop | 18/24 | 14/24 | 14/24 |
| Knowledge update | 15/24 | 18/24 | 16/24 |
| Term ambiguity | 13/24 | 13/24 | 14/24 |
| All | 46/72 | 45/72 | 44/72 |

Relative to the active control, the contextual reply rescued two
questions and regressed three (two-sided exact paired p = 1.000).
Relative to fresh main, both active arms regressed on the same
four multi-hop questions. The test provides insufficient evidence
to make single-reply supplementation the default.

The audit reconstructed all evidence pairs and replayed 148 answer
calls, including four retries, and 130 judge calls. The run cost at
most CNY 4.988364. The cumulative upper cost is CNY 396.572201, with
CNY 53.427799 remaining under the CNY 450 cap. Records are under
`bench-results/groupmem-reply-selection-20261208/`.

### Check original-source selection across identical preview lists

An offline comparison excluded the reserved 60 and used the 655
remaining questions from the two full selective-read runs. The
first opened source set differed on 525 cases. The source set
matched but the rendered context differed on 50 cases. The complete
reader contexts were identical on the remaining 80.

Both runs scored 432/655 on these cases. They disagreed on correctness
in 94 cases, including 80 with different opened source sets, six with
the same source set and different context, and eight with identical
context. In one disagreement the answer text was exactly the same.
The comparison measures repeatability at each stage. It leaves the
effect of a specific source change to controlled tests.

Choosing a correct answer retrospectively among the five earlier
policies covers 508/655. Adding the fresh replay increases this
retrospective count to 529/655. This calculation uses reference
verdicts to select among completed answers. The reachable candidates
still require a selection policy that works from the question and
the evidence alone. This diagnostic made no API calls.

### Fuse the original messages opened by two independent selections

The offline experiment combined the opened message IDs from the
two full runs on the same previews. It preserved the first three
starting passages and packed canonical originals using the fresh
reader's actual token count as each question's ceiling. Both
policies used the same union of candidates. One ranked by
reciprocal rank fusion. The other balanced rank agreement and
query overlap against similarity to messages already selected.
[Reciprocal Rank Fusion](https://cormack.uwaterloo.ca/cormack/cormacksigir09-rrf.pdf)
[Maximal Marginal Relevance](https://www.cs.cmu.edu/afs/cs/Web/People/jgc/publication/MMR_DiversityBased_Reranking_SIGIR_1998.pdf)

Both policies included the same set of opened originals on all
655 questions outside the reserved cohort. The resulting contexts
differed in 614 cases. Both averaged 5,438.3 tokens, below the
fresh reader's 5,618.3 token average on these cases. The audit
froze all candidate contexts before checking reference phrases.

| Cohort with a searchable reference phrase | Eligible | Earlier run | Fresh run | Fused context | Fused with diversity reranking |
| --- | ---: | ---: | ---: | ---: | ---: |
| All | 275 | 158 | 159 | 162 | 162 |
| Previous misses | 98 | 31 | 30 | 32 | 32 |
| Previous misses outside the development cohort | 70 | 19 | 19 | 20 | 20 |

The two additional prior-miss hits contained source text relevant
to the questions. One identified what needed stabilizing before
rework, and one recorded the earlier sign-off constraint. Of the
98 prior misses, 66 still lacked a visible reference phrase.
Neither selection had opened any message containing a matching
rare phrase on those 66 questions. This limits the effect of
reordering the same selected sources.

A separate diagnostic looked for those missing clues among five
already computed archive rankings. For the 50 remaining misses
outside the development cohort, taking the union of the first
26 results from each route exposed a clue on nine cases. Taking
the first 240 from each exposed a clue on 26 cases. The strongest
individual route, token-level late interaction, covered seven and
nineteen respectively. These are candidate availability counts.
A matching phrase still needs to be verified in its original
discussion before it can support the requested answer.

The evidence fusion remains an experimental benchmark component.
The run made no model API calls. The cumulative upper cost
remains CNY 396.572201, with CNY 53.427799 remaining. The outputs
are under `bench-results/groupmem-selection-fusion-20261208/`.

### Read the complete late-interaction candidate bank with DeepSeek

This diagnostic focused on 66 previous misses whose short reference
phrases remained outside the fused reader context. It used 16 cases
from development and 50 from the comparison cohort. Each case
exposed the same 240 canonical messages to `deepseek-v4-flash-0731`
in one request. The model proposed at most ten new source IDs with
contiguous quotes. The validator checked membership, previously
visible sources, and the original message body before opening the
selected originals. The fixed-rank and DeepSeek readers both had a
limit of ten originals and 1,200 source tokens.

| Evidence stage | Development (16) | Separate comparison (50) | All (66) |
| --- | ---: | ---: | ---: |
| Reference clue in the complete 240-message bank | 8 | 21 | 29 |
| Raw ranking, first 26 originals | 1 | 7 | 8 |
| Fixed rank packed under the reader limit | 0 | 4 | 4 |
| DeepSeek named a matching original | 4 | 6 | 10 |
| Matching original passed validation and reader packing | 3 | 5 | 8 |

In the 50-case comparison the DeepSeek packet gained three cases
with literal matches and lost two relative to the fixed rank
packet (two-sided paired p = 1.000). Of the 21 available clues,
15 matching originals were left unselected. One more was removed
when checking the requested quote. Packing retained every
validated matching original. Manual review found that one new
date match described a different event. This result measures
clue coverage and provides insufficient evidence for a paid
answer replay or a default selection change.

The audit reconstructed all 66 requests and the 508 valid quotes.
It replayed 69 successful response records and reconciled
85 requests. A serial retry completed four initially throttled
cases. One complete evidence array recovered a missing closing
brace before each quote was checked normally. The two policies
used the actual frozen bank from this experiment. Rebuilding this
bank with the smaller query batch moved two matching originals
inside rank 240 compared with the historical full-batch run. A
separate reconstruction reproduced both boundary changes.

The experiment cost at most CNY 6.130455 for 1,962,047 input
tokens and 27,146 output tokens. The cumulative upper cost is
CNY 402.702656, leaving CNY 47.297344 of CNY 450. The archived
requests and diagnostics are under
`bench-results/groupmem-deep-rerank-20261208/`.

### Follow missing evidence within an opened discussion

`examples.groupmem_scoped_followup` starts from originals opened by the
December 8 selective reader. It follows up to three reply edges within
each original discussion and examines nearby messages and occurrences
of distinctive terms from that original. The ranker emphasizes question
terms absent from the anchor. The same-pool control ranks by question
overlap. Both use the original authors, text, timestamps, and discussion
information from the public archive.
[T-Mem temporal evidence discovery](https://arxiv.org/html/2610.12874v1#S4)

The offline audit froze both rankings for all 655 questions outside the
reserved 60 before comparing them with reference phrases. In the 499
questions outside the recent development cohort, 70 prior misses had a
matchable reference phrase somewhere in the archive. Sources already
opened or visible to the reader were excluded from the candidate banks.

| Ranking of new sources | Matching cases in the first 10 | Matching cases in the first 26 |
| --- | ---: | ---: |
| Archived dense ranking | 6/70 | 7/70 |
| Dense interleaved with local question-only ranks | 6/70 | 9/70 |
| Dense interleaved with source-conditioned ranks | 8/70 | 13/70 |

At rank 26, the source-conditioned mixture gained six matches and lost
none relative to dense. It gained five and lost one relative to the
question-only mixture. The six newly matched cases included three
knowledge-update cases, two multi-hop cases, and one term-ambiguity case.
All six came from Finance and Technology. This measures candidate source
availability. This stage made no API calls. Its records are under
`bench-results/groupmem-scoped-followup-20261208/`.

Seed 121260 selected 48 cases from the 499-case cohort for live paired
evaluation. The sample includes 12 cases each for knowledge update,
multi-hop, and term ambiguity, and four per remaining type. Both active
readers preserved the complete frozen context and packed up to 1,800
extra tokens from their first 26 results with the same excerpt rule.
All new answers and verdicts used `deepseek-v4-flash-0731` and the frozen
prompts. Four cases shared identical reader inputs.

| Reader | Correct out of 48 | Mean extra evidence tokens |
| --- | ---: | ---: |
| Frozen selective original reads | 25 | 0 |
| Dense follow-up | 28 | 1,769 |
| Dense plus source-conditioned follow-up | 27 | 1,763 |

Source-conditioned follow-up rescued seven and regressed eight relative
to dense (two-sided exact paired p = 1.000). Seven rescues and five
regressions were observed against the saved baseline. Of the 16 cases
with a distinctive reference phrase in the archive, 13 had a match in
both reader inputs and three had a match in neither. Six verdict changes
occurred on cases where both inputs already contained a matching phrase.
Case review found examples of a correct date shortened to a weekday and
an answer following a differently scoped safety check. The paired scores
support retaining the route as a benchmark experiment. The verified full
result remains 470/715.

An offline replay applied the exact paid-reader packing to the 70
eligible misses. The dense and source-conditioned arms supplied an
excerpt with a reference phrase in five and eight cases, respectively.
All five dense matches were retained. Of the six cases with a novel
matching candidate in the source-conditioned mixture, four retained
the source after packing and three displayed the matching phrase.
This check isolates losses from the token limit and excerpt selection.
It generated no new answers or paid requests.

The audit replayed 177 model responses and reconciled all requests.
The run cost at most CNY 3.407478, bringing the cumulative upper bound
to CNY 406.110134. Under the subsequently updated CNY 500 project cap,
CNY 93.889866 remains. The paired inputs, scores, and audit are under
`bench-results/groupmem-scoped-followup-20261208/paired/`.

### Share scope labels across follow-up evidence

An offline replay compared two packings of the same 26 ranked
follow-up candidates. Both retained the complete December 8 reader
prefix and capped additions at 1,800 tokens. The compact arm renders
an exact excerpt from each candidate before spending remaining tokens
on adjacent clauses. Repeated channel and phase labels appear once.
Source ID, speaker, timestamp, and original offsets accompany each
excerpt. The replay used all 655 questions outside the reserved 60.

| Cases with an archive phrase match | Count | Previous packing with phrase | Shared scope packing with phrase |
| --- | ---: | ---: | ---: |
| All eligible cases | 275 | 30 | 31 |
| Remaining cohort, previous misses | 70 | 8 | 11 |
| Remaining cohort, previous successes | 129 | 14 | 11 |

The counts cover phrases displayed in the added excerpts. On the 275
eligible cases, the original packing averaged 18.9 new source IDs and
1,769.8 added tokens. Shared scope packing averaged 25.4 IDs and 1,687.1
added tokens. Both traces include exact original offsets or whole
originals. The offline effect supports an optional compact format.
The replay generated no new answers or paid requests. Records are under
`bench-results/groupmem-followup-pack-20261209/`.

### Ground decision updates in a specific prior state

The decision writer prototype tracks a subject within a conversation
scope. A confirmed change must resolve the current predecessor and
show either its old value in the new quote or a validated reply path.
The earlier value stays in the history. A suggestion, conditional
proposal, or competing assertion stays outside the active state.
The model may cite a numbered original excerpt. The runtime obtains
its text and offsets directly from the public message. A later batch
can receive active-state references for the same scope and use them as
predecessors. Tests check that these references are unavailable as
new sources and cannot bind a different scope.
[EGMemory evidence chains and active state registry](https://arxiv.org/html/2609.23465v2#S3)

On seed 121403, DeepSeek-V4-Flash processed 16 source-only windows
across four domains, with the same 320 message occurrences in both
variants. The scorer examined writer records and original evidence.
No question, reference answer, or benchmark verdict entered the writer.

| Writer interface | Proposed records | Invalid source reference, format, or copied value | Established heads | Verified replacements |
| --- | ---: | ---: | ---: | ---: |
| Copy the quote and name the message | 284 | 148 | 1 | 0 |
| Select a numbered original excerpt | 200 | 5 | 5 | 0 |

These counts describe source validation and rule-based admission. The
numbered interface resolves quote-copy errors, while resolving the
correct decision subject and its existing state requires further work.
The next-batch registry was tested with fixture messages and was outside
the 16-window comparison. The two probes cost at most CNY 0.583575,
bringing the cumulative upper bound to CNY 406.693709. CNY 93.306291
remains under the CNY 500 cap. The live writer receipts and audits are
under `bench-results/groupmem-state-writer-20261209/` and
`bench-results/groupmem-state-writer-numbered-20261209/`.

### Compare original decision pairs with and without version labels

The trial used 48 questions across the four domains and kept the
complete saved evidence from the 475/715 reader. The selector saw
only excerpts already displayed to the reader. It proposed an
earlier and later excerpt from the same decision. The validator
checked source offsets, chronology, discussion scope, a change
cue, and either shared wording or a verified reply path. The
verbatim-pair and labeled-pair arms appended the same original
excerpts. Labels distinguished revision wording from tentative
wording without changing any stored Room decision.
[SpeakerMem-R1 query-conditioned evidence](https://arxiv.org/html/2609.26780v1#S3.SS3)
[T-Mem temporal memory structuring](https://arxiv.org/html/2610.12874v1#S4.SS3)

| Evidence under the same DeepSeek V4 Flash reader and judge | Correct |
| --- | ---: |
| Frozen context, reanswered | 26/48 |
| Frozen context with a verified verbatim pair | 26/48 |
| Same pair with earlier and later labels | 26/48 |

The selector ran on 42 cases and proposed 72 links. Two passed.
Sixty links lacked a recognized change cue in the proposed later
excerpt and 48 lacked the same literal subject in both excerpts.
A link can fail both checks. The two active cases received negative
verdicts in all three arms. The other 46 reused the fresh ordinary
answer. This comparison establishes the selector's low activation
rate and leaves the effect of labels on a broader cohort unresolved.

The audit replayed 147 model responses. The cost upper bound was
CNY 2.324466. The cumulative upper cost is CNY 669.788435, leaving
CNY 80.211565 under the CNY 750 cap. The replay entry point is
`examples.groupmem_decision_contrast_trial`; packets and receipts
are under `bench-results/groupmem-decision-contrast-20261210/`.

The follow-up creates numbered pairs before selection to remove
the need for the model to copy a shared subject or invent a link.
The four-domain offline replay offered 3,949 pairs across 474/715
questions, including 76/107 knowledge updates. On the original
48 cases, 31 had an offer. Among 59 update questions with a
searchable reference phrase already in the frozen evidence, the
first pair retained a matching phrase in nine cases and all
eighteen possible offers retained one in 15. This measures literal
coverage in the candidate inventory. It leaves selection quality
and fresh answer accuracy untested. This replay made zero model
calls. See `bench-results/groupmem-decision-inventory-20261210/`.

### Probe Room revisions with ValidMem records

ValidMem v1.1 separates replacement of a fact from expiry and
queries both current and historical states. The probe pins dataset
revision `786d5cd` and uses all 466 stores, covering all 1,381
referenced source records. It imports the publisher's explicit
supersession links as declared, quote-backed Room decisions through
the existing HeavenBase service dispatcher. It exercises logical
reads immediately before and after each accepted replacement.
The probe does not infer links from the benchmark questions.
[ValidMem v1.1 dataset](https://huggingface.co/datasets/Zhou11Alex/ValidMem/tree/786d5cd9f18e65bff6172d81fcb7c9009350a400)
[Validity Is Not Visibility](https://aclanthology.org/2026.emnlp-main.260/)

The Room verified 367 of 372 supplied replacement links at both
sequence boundaries. Three predecessors were unavailable at the time
of ingestion, and two links branched from a predecessor that was
already replaced. In 260 of the 283 cases with expiry distractors,
the native current-state read still returned at least one such
record. An offline current-day filter using the dataset's supplied
expiry dates reduced that to 41 cases. The same filter removed at
least one reference source in 28 cases. A reader needs to determine
whether the user is asking for the current or a historical state
before applying a date filter.

The entry point is `examples.validmem_state_probe`. Its output
measures Room behavior given supplied annotations, with zero model
calls or benchmark question answers. It leaves the native API and
the GroupMemBench score unchanged.

### Separate missing decision evidence from reading errors

This ablation covers all 107 knowledge-update questions. Both
selectors received only the originals already displayed in the
475/715 reader. One selected evidence from the question alone.
The other also saw the reference answer to test whether a sufficient
set of supporting originals was already visible. A complete selection
supplied up to four numbered originals to a fresh answer call.
The answerer received the cited text and question. The reference
was available only to the assisted selector and the final grader.
Incomplete selections reused the fresh ordinary read. The same
`deepseek-v4-flash-0731` model and judge prompts scored all readers.
[EvalMem operation-level diagnosis](https://arxiv.org/html/2609.22231v1#S2.SS2)

| Reader input | Correct out of 107 |
| --- | ---: |
| Fresh read with the full saved evidence | 58 |
| Short selection from the question alone | 47 |
| Short selection with reference-assisted diagnosis | 62 |

Question-only compression rescued four and regressed 15 (two-sided
exact paired p = 0.019). Among the regressions, seven of eleven with
a complete reference-assisted evidence set omitted at least one
source in that set. On four, the blind selection retained all of
those source IDs and still regressed. The reference-assisted route
rescued 13 and regressed nine (p = 0.523). Those outcomes quantify a
diagnostic and do not estimate what a reference-blind selector can do.

Of the 52 previously missed questions, the semantic audit reported
complete support on 22, partial support on 12, absent support on 17,
and unresolved competing evidence on one. Reading only the
reference-assisted originals gave a correct answer on 14 of the 22
complete cases. In 11 of those 14, the fresh full-context read
still missed. Seven complete cases lacked a literal reference
match in the original context. Among the 30 without complete support,
ten had a literal clue elsewhere in the complete 240-candidate BGE
bank. A phrase match in that bank does not establish the full answer.
These counts combine model judgments and source checks on the
observed inputs. They do not assign a definitive cause to every miss.

The existing question-only update trigger matches 103 of the
107 knowledge-update questions and 59 of the 608 other questions.
A runtime rollout would therefore also need controls on those
other question types. This study keeps the ordinary context as
the default.

The audit replayed 680 successful model responses. The cost upper
bound was CNY 9.402396. Cumulative upper cost reached CNY 679.190831,
leaving CNY 70.809169 under the CNY 750 cap. The full recorded
GroupMemBench score remains 475/715. Use
`examples.groupmem_witness_ablation` with `preflight`, `live`, or
`audit`. Protocols, original selections, grades, and attribution
checks are under `bench-results/groupmem-witness-ablation-20261210/`.

### Look inside and beyond the dense bank for missing updates

This diagnostic covers the 30 prior knowledge-update errors for
which the semantic audit did not find complete support in the
displayed evidence. Each input retains the complete saved context.
The dense bank includes all 240 ranked originals. An alternate
240-original bank excludes every dense candidate and every visible
source. It uses lexical overlap with the question and reference
answer to find additional candidates for diagnosis. Both banks
were frozen before selecting sources. Their mean lengths were
28,301.5 and 26,295.7 source tokens, respectively.

The question-only and reference-assisted selectors see the same
dense bank. The additional reference-assisted selector sees the
outside bank. A complete selection can add verified originals
under 2,000 tokens. The same fresh ordinary reader, all three
answerers, and the judge use `deepseek-v4-flash-0731`. The answer
prompt receives only the displayed evidence and question.

| Reader | Correct out of 30 | Cases with appended originals |
| --- | ---: | ---: |
| Ordinary context | 1 | 0 |
| Question-only dense selection | 1 | 1 |
| Reference-assisted dense selection | 7 | 15 |
| Reference-assisted selection outside the dense bank | 6 | 21 |

The dense diagnostic rescued six and the outside diagnostic rescued
five relative to the fresh ordinary reader. The two sets of rescues
were disjoint. Each rescue appended at least one original from a
discussion phase already represented in the reader's context. In the
six dense rescues, only two kept all appended sources within the
first 160 dense results. The literal audit found a matching phrase
in the dense bank for ten questions and in the outside bank for 14.
The union covered 20. These are source-discovery diagnostics and
leave the capability of a reference-blind system unproven.

The question-only selector returned complete on 24 questions. On
23 of those it selected no new source. This identifies a failure
to pursue new evidence even when the existing context was judged
incomplete in the previous diagnostic.

The audit replayed all 223 responses, with a cost upper bound of
CNY 11.666280. The cumulative upper cost through this stage was
CNY 690.857111. The protocol, source checks, and paired reads are
under `bench-results/groupmem-missing-update-probe-20261210/`.
Use `examples.groupmem_missing_update_probe` with `preflight`,
`live`, or `audit`.

### Select new evidence before comparing it with the retained context

A follow-up uses the same 30 diagnostic cases and the same complete
dense banks. The selector reads only previously unseen originals.
The answerer still receives the saved context in full. Allowing
sources that support only part of the decision yielded 6/30 correct,
with additions on 29 cases. The fresh ordinary reader scored 1/30,
and opening new sources only when their support was complete also
scored 1/30. The partial-source policy rescued five and regressed none
on this set of prior errors (two-sided exact paired p = 0.063).
The audit replayed 148 responses at a cost upper bound of CNY 4.567371.

The independent comparison selected 48 other questions using a fixed
seed from questions matching the question-only update trigger. It
excluded the 30 development cases and the reserved cohort. Each
domain contributed eight knowledge updates and four other questions.
Selection did not use earlier answers or verdicts. The reader received
the identical original context in both arms, with up to 2,000 tokens of
complete or partial new evidence available only in the supplement arm.

| Independent cohort | Fresh ordinary | Independent selection with appended evidence |
| --- | ---: | ---: |
| Knowledge updates | 24/32 | 22/32 |
| Other matched questions | 10/16 | 11/16 |
| All | 34/48 | 33/48 |

The supplement rescued three and regressed four (two-sided exact
paired p = 1.000). All four regressions were knowledge updates.
The supplement was active on 44 cases and added an average of 341.5
tokens across the cohort. One regression used a different sequence
for timestamp schema verification and QA after seeing additional
same-phase messages about QA. A retrospective fallback allowing supplementation
only when all appended sources were in an already visible phase
scored 31/48. It suppressed two rescues and retained all four regressions.
The scope condition alone is insufficient to adopt the supplement.

The independent audit replayed 228 responses and cost at most
CNY 7.203312. The cumulative upper cost across the project was
CNY 702.627794, leaving CNY 47.372206 under the CNY 750 cap.
The verified full GroupMemBench score remains 475/715.
The runners, receipts, and retrospective phase analysis are under
`bench-results/groupmem-unanchored-selection-20261210/` and
`bench-results/groupmem-independent-bank-20261210/`.
Use `examples.groupmem_independent_bank_trial` with `preflight`,
`live`, or `audit` for the independent trial.

### Follow a concrete subject through the conversation archive

TransMem retrieves evolving personal preferences from factual anchors and
then follows stored transitions. This offline team-memory test evaluates
a narrower mechanism that connects original messages by shared wording.
[TransMem paper](https://arxiv.org/abs/2611.10683)

All 715 cases kept the complete context from the 475/715 replay. The
archive router used up to 12 question-matching excerpts already visible
in that context. It searched for later messages within their discussion
phases and declared successor phases. Two variants ranked sources by
rare shared words or by ordered pairs of adjacent content words. The
scope control used question terms within the same phase and time limits.
The dense control used independently sealed BGE rankings with
continuation segments. The combined arm alternated dense and phrase
results. Each arm considered its first 26 results for a supplement of
up to 10 complete original messages and 1,600 additional tokens.

The table counts cases among the 68 prior errors with a searchable
reference phrase missing from the original reader context. The audit
used reference answers and prior verdicts after retrieval and packing
were sealed.

| Ranker | Source in top 100 | Source in top 26 | Phrase visible after packing |
| --- | ---: | ---: | ---: |
| Scope and question terms | 12 | 2 | 0 |
| Shared rare words | 12 | 4 | 1 |
| Shared rare phrases | 9 | 2 | 1 |
| Dense continuations | 14 | 2 | 1 |
| Dense and shared phrases | 12 | 2 | 2 |

Among the 68 cases, 41 had a matching original in an anchored phase
family and 31 had one after a matching anchor. Of the 11 earlier
reference-assisted rescues, eight had at least one appended diagnostic
source within the forward scope. Phrase ranking found such a source
in the first 100 for five, and none of those diagnostic sources were
packed. The combination with dense retrieval exposed one extra phrase
compared with dense retrieval alone. That question was already part of
the earlier reference-assisted diagnosis.

The small coverage gain supports archiving this candidate. No answer
model or judge was called, so the full answer score remains 475/715 and
the remaining budget stays CNY 47.372206. The archived rankings,
checksums, and per-case audit are in
`bench-results/groupmem-subject-links-20261210/`. With the same local
assets and dependencies, reproduce the two stages with:

```sh
python -m examples.groupmem_subject_links_trial prepare \
  --dataset-dir groupmem-source --assets bench-results \
  --output bench-results/groupmem-subject-links-20261210
python -m examples.groupmem_subject_links_trial audit \
  --dataset-dir groupmem-source --assets bench-results \
  --output bench-results/groupmem-subject-links-20261210
```

### Index original events across discussion phases

Dense X Retrieval compares smaller retrieval units, and LongMemEval
evaluates search keys expanded with facts. This experiment indexes
137,601 original excerpts with decision, change, schedule, or ownership
cues. The index is built from the complete four-domain archive before
search queries are used. Each excerpt keeps its source ID and character
offsets. The contextual key adds its phase, topic, and the original
parent excerpt for a referential reply with a verified older parent in
the same channel. Search keys and cue labels guide retrieval. The reader
receives original text with its source identity.
[Dense X Retrieval](https://arxiv.org/abs/2312.06648) ·
[LongMemEval](https://arxiv.org/abs/2410.10813)

The offline test replays all 715 cases with the frozen 475/715 reader
context. It compares the existing BGE continuation ranking with
whole-message ranking within the event sources, direct BGE ranking of
the event excerpts, and ranking with the enriched event keys. A fused
arm uses reciprocal rank fusion of the global continuation and event
key results. The span arm returns the exact excerpt that ranked highest
for each source. Each arm considers the same depth of 26 and appends no
more than 10 excerpts or complete originals and 1,600 tokens.

Among 68 prior errors missing a searchable reference phrase, 56 have
a matching original in the event index and 40 have a match in an
indexed excerpt. The reference phrases and previous verdicts enter
only the audit after the rankings and packets are sealed.

| Ranker | Source in top 100 | Source in top 26 | Phrase visible after packing |
| --- | ---: | ---: | ---: |
| Global dense continuations | 14 | 2 | 1 |
| Dense complete messages in the event index | 12 | 3 | 1 |
| Dense event excerpts | 10 | 7 | 5 |
| Dense contextual event keys, full originals | 18 | 14 | 9 |
| Fused dense continuations and event keys | 20 | 12 | 5 |
| Dense contextual event keys, winning excerpts | 18 | 14 | 5 |

The best packed event arm gives nine new hits relative to global dense
continuations and misses the continuation arm's one hit. The new hits
cover all four domains. Manual inspection of three hits in the first two
domains found relevant originals about two policy changes and a
document URL. These evidence counts are separate from answer accuracy.
The offline replay made zero model API calls.

The sealed event offsets, vector hashes, rankings, and audit are in
`bench-results/groupmem-event-index-20261210/`. Run the following commands with the local assets.

```sh
python -m examples.groupmem_event_index_trial ranks \
  --dataset-dir groupmem-source --assets bench-results \
  --output bench-results/groupmem-event-index-20261210
python -m examples.groupmem_event_index_trial audit \
  --dataset-dir groupmem-source --assets bench-results \
  --output bench-results/groupmem-event-index-20261210
```

The independent answer test uses 32 cases sampled by domain and
category before the remaining domain rankings were known. It excludes
the reserved cohort, the 30 reference-assisted development cases,
and the earlier 48-case supplemental-source comparison. None of the
32 cases had a new literal reference phrase in either supplement arm.
The answer trial measures whether adding the event-ranked sources
helps or harms these fresh readers. Answer conversion on the newly
found reference-phrase hits requires a separate targeted comparison.

All three arms used the same starting context, pinned
`deepseek-v4-flash-0731` answerer and judge, and the same answer token
limit and empty-answer retry. Both supplement arms used the same
packing budget.

| Category | Fresh ordinary | Dense continuation supplement | Event-key supplement |
| --- | ---: | ---: | ---: |
| Knowledge update | 13/14 | 12/14 | 12/14 |
| Multi-hop | 6/8 | 8/8 | 6/8 |
| Temporal | 9/10 | 9/10 | 8/10 |
| All | 28/32 | 29/32 | 26/32 |

Event-key supplementation rescued no answers and regressed two against
the ordinary reader and three against the dense control. One answer
replaced the schema policy for approved unknown fields with a
hard-rejection rule from a discussion about late vendor schema drift.
Mean added length was 1,130.2 tokens for event keys and 1,124.5 for
dense continuations. The extra source channel is useful for discovery,
with insufficient evidence to append its results by default.

The audit replayed all 169 saved responses. The cost upper bound was
CNY 3.735627 at Model Studio's peak rates before discounts. Cumulative
upper cost is CNY 706.363421 and the remaining budget is CNY 43.636579.
The best verified full answer result remains 475/715.
[Model Studio pricing](https://help.aliyun.com/zh/model-studio/model-pricing#deepseek)

Replay the paid comparison from the sealed roster and responses in
`bench-results/groupmem-event-index-20261210/` without a credential.

```sh
python -m examples.groupmem_event_index_answer_trial audit \
  --dataset-dir groupmem-source --assets bench-results \
  --output bench-results/groupmem-event-index-20261210
```

### Qualify additional event evidence before answering

A retrospective replay isolated the nine prior misses with a new literal
reference phrase in the sealed event-key packet. The ordinary reader
answered 0/9 correctly. The event-key supplement answered 3/9 correctly,
one each in knowledge updates, multi-hop reasoning, and term ambiguity.
Both arms used fresh answers and grading with the pinned
`deepseek-v4-flash-0731`. This sample was selected using the earlier
reference-based audit, and its score describes only this diagnostic.
All 36 model responses were replayed from receipts at an upper cost of
CNY 0.693183.

The subsequent offline replay tests which retrieved sources to pass to
the original reader. Corrective RAG uses a relevance assessment before
deciding how to use retrieved material. Here the relevance checks run
locally over original text and verified project, phase, and reply
metadata. The original context remains the starting point for each arm.
The checks never receive the answer or a previous verdict.
[Corrective Retrieval-Augmented Generation](https://arxiv.org/abs/2401.15884)

The subject check uses query terms, declared scope, and an answer-type
cue. The stronger requirement also asks the candidate to match the
question more closely than every visible original. The linked-source
check permits an exact named artifact path or local subject matches.
When a reply refers to an earlier rule or decision, this check can
include the verified parent in the same phase. It admits up to three
candidate messages and any qualifying parent originals within the
same 1,600-token cap.

| Supplement policy | Cases with an addition | New phrases in 68 prior misses | Preserved phrases from the 3 retrospective rescues |
| --- | ---: | ---: | ---: |
| Ungated event-key results | 715/715 | 9/68 | 3/3 |
| Subject and answer type | 291/715 | 3/68 | 0/3 |
| Stronger than visible evidence | 13/715 | 0/68 | 0/3 |
| Linked-source qualification | 202/715 | 3/68 | 3/3 |

The linked-source check retained the three verified clues from
development with mean additional context of 297.4 tokens when active.
Among the 32 earlier fresh comparisons, the policy would reuse the
ordinary context for 26 and change six. Its answer outcome for those
six requires a fresh response. The 202 triggered cases include 85 of
the archived 240 errors. With the other 513 answers held fixed, this
route's maximum possible score is 560/715, below the 572 required for
80%.

The conversion receipts are under
`bench-results/groupmem-event-conversion-20261210/`. The qualification
packets and audit are in
`bench-results/groupmem-event-linked-qualification-20261210/`. These
commands replay the two audits with the local assets.

```sh
python -m examples.groupmem_event_conversion_trial audit \
  --dataset-dir groupmem-source --assets bench-results \
  --output bench-results/groupmem-event-conversion-20261210
python -m examples.groupmem_event_qualification_trial audit \
  --dataset-dir groupmem-source --assets bench-results \
  --output bench-results/groupmem-event-linked-qualification-20261210
```

The 24-case answer comparison sampled six triggered questions per
domain, excluding the conversion cases, the earlier event and
independent-bank pilots, and the reserved cohort. The ordinary reader
scored 16/24. The linked-source reader scored 19/24, rescuing three
with zero regressions (exact paired p = 0.25). Both used fresh answers
and grading with the pinned model. The linked reader added 219.7
tokens per selected question on average. All 91 responses were
replayed from receipts. The upper cost was CNY 1.584396, bringing
cumulative upper cost to CNY 708.641 and leaving CNY 41.359 before
the final comparison. The sample conditions on activation of the
new policy and does not estimate accuracy across all 715 questions.

The full paired test covers all 715 questions pinned at
`461f00c`. Both arms start from the same archived selective-retrieval
context. The qualified route appends event evidence on its 202
activations. The model answers and the judge evaluates every question
afresh. When the two contexts are identical, both arms share the
newly generated answer within that case. This protocol measures the
effect of the qualified supplement on a fixed retrieval stage.

| Group | Ordinary | Linked-source qualification | Improved | Regressed |
| --- | ---: | ---: | ---: | ---: |
| Knowledge update | 51/107 | 53/107 | 6 | 4 |
| Multi-hop | 125/182 | 127/182 | 3 | 1 |
| Temporal | 131/162 | 129/162 | 0 | 2 |
| Term ambiguity | 51/106 | 49/106 | 3 | 5 |
| User implicit | 37/49 | 39/49 | 3 | 1 |
| Abstention | 66/109 | 67/109 | 3 | 2 |
| All | 461/715 | 464/715 | 18 | 15 |
| Activated cases | 116/202 | 119/202 | 18 | 15 |
| Outside the three event development and pilot cohorts | 417/650 | 421/650 | 15 | 11 |

The full difference is three cases (exact paired p = 0.728). The
event route added 84.0 tokens per question on average. The full
candidate scored 11 fewer correct answers than the archived 475/715
reference, and the fresh ordinary reader scored 14 fewer. The archive
comparison preserved the same evidence but used a different newline
after the asker field. The two fresh arms shared the same formatting,
so their paired comparison isolates the added source route within
this replay. The results leave the route experimental.

Of the archived reference's 240 misses, 44 had a matching literal
phrase in the existing reader input, 68 had one elsewhere in the
archive, and 128 had no searchable literal phrase under this audit.
The last group includes all 43 abstention misses. This audit measures
literal overlap, so it leaves semantic and inferred evidence for a
separate analysis.

The audit reconstructed 1,817 successful model responses, including
26 answer retries, and all 715 paired outcomes. The full replay took
19.5 minutes from the first request to the final result. Its cost
upper bound was CNY 34.114917. The total project upper cost is
CNY 742.755917, with CNY 7.244083 remaining under the CNY 750 cap.

The full protocol, answers, and audits are under
`bench-results/groupmem-event-linked-full-20261210/`. The following
command replays the results from their saved responses.

```sh
python -m examples.groupmem_event_qualification_full audit \
  --dataset-dir groupmem-source --assets bench-results \
  --output bench-results/groupmem-event-linked-full-20261210
```

### Verify full reader requests against archived receipts

This audit verifies 3,575 scored outcomes against answer and judge
requests across five scored policies: the historical MiniLM full
reader, December 8, the question-interpretation replay, and the two
full event-qualification arms. It checks the published question files
and prompts, the common provider adapter, and the hash of each
selected response receipt. Reused responses are resolved to their
original request. The audit does not regenerate answers or grades.

The historical 475/715 reader and the fresh 461/715 ordinary arm had
identical evidence on all 715 questions. The historical reader inserts
a blank line after the asking user. The ordinary paired runner uses a
single newline at that point. Their exact answer-request fingerprints
matched on zero questions. The comparisons record 43 improvements and
57 regressions. They produced the identical answer and judge request
on 193 questions, with one differing verdict among those 193.
The 14-case difference does not measure model variability under
byte-identical inputs and cannot be attributed to the newline alone.

Across the five policies, 285 questions had an identical successful
judge request sent in more than one policy, excluding reuse within
the paired run. Two questions had conflicting verdicts for such a
request. This measures repeated grading of the same answer string
under the same saved request parameters. It does not estimate how
the judge evaluates different answers for a question.

The audit also traced six prior errors for which the revisions or
scoped retrieval experiments surfaced a new matching source beyond
the global event-key packet. None of the five archived readers showed
the relevant phrase from that exact original. Three questions did
have a correct answer in an archived run without that source. One
of the six matches is a nearby delivery date rather than the date
of the event requested. The other sources require fresh reading to
measure their contribution.

The full receipts audit is in
`bench-results/groupmem-answer-provenance-20261210/`. It made zero
API calls. Match the complete answer request as well as the passage
hash when comparing future historical and fresh controls.

```sh
python -m examples.groupmem_answer_provenance \
  --dataset-dir groupmem-source --assets bench-results \
  --output bench-results/groupmem-answer-provenance-20261210
```

### Compare archived answers against common original evidence

The local verifier replayed all 715 questions using four sealed
DeepSeek answer streams: the 475/715 historical best, the two recent
full paired arms, and the December 8 replay. It deduplicates exact
answer strings, extracts up to three claims, and scores each claim
against up to four distinct source messages. The evidence pool is the
same for every candidate for a given question. It uses the complete
historical reader inputs, earlier reader inputs, and the qualified
event supplement. The verifier kept the historical answer on low
support, close scores, or insufficient evidence.

The selector uses the pinned quantized DeBERTa NLI model solely to
score source support. The answer text and saved judgments stay tied
to their original DeepSeek runs. Candidate grades are consulted only
after choices are sealed. The experiment uses archived answer text
and grades throughout.
[Retrieving Support to Rank Answers](https://aclanthology.org/2025.emnlp-main.1778/) ·
[DeBERTa NLI checkpoint](https://huggingface.co/Xenova/nli-deberta-v3-small/tree/6bc2a55c7c0f7e2bc68de60bb248e523e2612abb)

| Comparison | Cases | Correct | Improved | Regressed |
| --- | ---: | ---: | ---: | ---: |
| Historical default | 715 | 475 | 0 | 0 |
| Local source verifier | 715 | 471 | 4 | 8 |
| Local verifier with value checks | 715 | 470 | 2 | 7 |
| Retrospective four-stream union | 715 | 545 | 70 | 0 |

The verifier made 63 switches, with an exact paired p of 0.388 for
the score difference. Case review found a deadline copied from a
different task and a reviewer role substituted for a named backup.
On 24 synthetic pairs with a nearby distractor, the model preferred
the supported assertion on 19. In 10 cases it nevertheless assigned
strong support to a false assertion, concentrated in approval and
scope changes. On the 33 earlier full-run verdict flips, the same
model called five answer pairs mutually entailing, including a
concrete assertion versus an explicit statement of missing evidence.
The latter example rules out using that confidence as a measure of
judge disagreement. A follow-up required date and URL values in a
selected answer to match a supporting witness. It allowed calendar
values resolved from relative wording in that witness and preserved
date precision. This rejected 11 of the 63 switches, including one
regression and two rescues. Verifying the value alone leaves the
task, authority, and decision status unresolved.

A separate coverage audit added the older archived full answer
streams. At least one saved answer was judged correct for 608 of
715 questions. The count remained 608 when candidate answers with
conflicting saved verdicts on identical normalized text were
excluded. Relative to the 475/715 best run, 133 misses had a
correct archived alternative. Reaching 80% with these alternatives
alone would require recovering at least 97 of those opportunities
without regressing an existing correct case. This is a retrospective
coverage bound using reference verdicts to identify available answers,
while the runnable selector scored 471/715.

The model files, sealed per-domain choices, flips, synthetic stress
cases, and coverage audit are under
`bench-results/groupmem-answer-entailment-20261210/`. The model weight
hash matches the pinned publisher artifact. This round spent CNY 0.
The project upper cost remains CNY 742.755917.

```sh
python -m examples.groupmem_answer_entailment_trial rank \
  --dataset-dir groupmem-source --assets bench-results \
  --output bench-results/groupmem-answer-entailment-20261210
python -m examples.groupmem_answer_entailment_trial audit \
  --dataset-dir groupmem-source --assets bench-results \
  --output bench-results/groupmem-answer-entailment-20261210
```

### Verify the relationship in an archived DeepSeek answer locally

The local verifier compares original evidence against the audited
DeepSeek answer pool. It groups surface-identical answers and gives
each candidate the same packet of exact conversation excerpts. The
packet reconstructs passages from the historical reader, earlier
complete contexts, and the event supplement. Each excerpt retains
its original message ID, speaker, recorded role, discussion, and
timestamp. The verifier receives the original question. It produces
only a candidate choice and source pointers. The historical answer
stays the default when the verifier abstains or two presentations of
the options disagree. The audit can also require both presentations
to cite the same original message.

The 4-bit Qwen3 checkpoint runs on device as a verifier. Every
candidate answer and formal stored judgment comes from the
archived DeepSeek runs. The packet builder and selector have no
reference-answer input. The scored comparison samples sixteen
eligible cases from each of the six question types before examining
their saved verdicts.
[Pinned MLX checkpoint](https://huggingface.co/mlx-community/Qwen3-4B-Instruct-2507-4bit/tree/50d427756c6b1b2fe0c0a10f67fbda1fc8e82c1b)

The local verifier selected the supported claim in both choice
orders on 22 of the 24 existing nearby-task counterexamples.
Dates, owners, and approvals each scored 6/6. Distinct workstream
status scored 4/6. In those two errors the first order succeeded
and the reversed order selected the wrong state. The earlier
DeBERTa classifier preferred the supported claim on 19 of the 24
source/claim pairs, using independent support probabilities. The
pair tests use synthetic text and different inference methods.

| 96 archived cases, with at least two distinct answers each | Correct | Changed answers | Rescued | Regressed |
| --- | ---: | ---: | ---: | ---: |
| Historical answer | 59/96 | 0 | 0 | 0 |
| First option order | 63/96 | 22 | 5 | 1 |
| Agreement across both orders | 62/96 | 10 | 3 | 0 |
| Agreement and shared original source | 62/96 | 10 | 3 | 0 |

The two-order rule rescued one multi-hop, one temporal, and one
term-ambiguity case. The exact paired difference is inconclusive
(two-sided p = 0.25). At least one archived candidate had a consistent
correct verdict in 84 of these 96 cases. The local verification ran in
12.8 minutes. This comparison measures selection among saved answers on
a stratified sample. The best fresh full score remains 475/715.

The independent 96-question cohort excludes every case from the first
sample and keeps the same model, packet and decision rules. The
two-order rule scored 54/96 against 55/96 for the historical answers.
It rescued two, regressed three, and made six switches. Requiring a
shared source ID yielded the same decisions. Local inference took
12.6 minutes with zero API calls. Across both cohorts the rule scored
116/192 against 114/192, with five rescues and three regressions.
The independent result leaves the verifier outside the default reader.
For example, both option orders accepted a deadline for locking a
broader policy in a question about a specific validation deadline.

In a separate audit of the first 96 cases, 25 of the 37 historical misses
had a consistent correct candidate. The first pass abstained on 11,
kept the historical answer on five, and proposed a different wrong
answer on four. It proposed a correct answer on five and the reversed
option order retained three. A literal reference phrase appeared in the
packet on five of the 25 recoverable cases. Other wording can convey
the same relationship, so phrase matching is an exposure measure.

Across all 715 questions, the best two-stream and three-stream subsets
that include the historical reader have retrospective answer coverage
of 530 and 559 respectively. Four streams reach 578. Selection of
these subsets uses saved judgments on the full benchmark. At 80% the
four-stream subset would have to recover 97 of its 103 available
historical misses before allowing for regressions. A practical reader
needs additional evidence or stronger first-pass answers. Across all
ten streams, the largest group without a judged-correct candidate
is knowledge update (30/107), followed by multi-hop (25/182).
Joining those 30 knowledge-update misses to the sealed witness
ablation found seven with complete support in the original evidence,
six partial, 16 absent, and one conflicting. Rereading the complete
historical context answered none of the 30. A question-only
selection recovered one. The reference-assisted selector recovered
four when a fresh reader received its selected originals. That
selection consults the reference and measures diagnostic headroom.
In the conflicting case, the archive contains a July 11 proposal
for a 50% threshold or no qualified alternate (Msg_4532) and a
July 14 project-manager message closing the map at above 70%
(Msg_10188), followed by further discussion of both rules in the
same scope. Those sources require separating proposals from closed
decisions even when the reference favors the proposal.

The lookup traces also quantify how often a larger search budget
could apply. In the early 96-question native run, 21 reached the
12-lookup limit. In the later 36-question matched browser run with
the same archive tools, Team averaged 7.75 admitted lookups and
Codex 9.58 under a limit of 30. One Team case and two Codex cases
reached 30. Codex reported 27.59 calls in EvoGroup's external
evaluation, which counts independently issued requests and uses
its own protocol. The matched traces motivate improving how the
reader chooses its next lookup.
[EvoGroup Appendix A.1](https://arxiv.org/html/2611.03868v1#A1)

Two local batch profiles over the same 16 previously scored cases
took 123.4 seconds at width four and 132.7 seconds at width eight.
Both preserved the validated choices on all 16. At width eight the
machine reported more than 9 GiB of swap in use and the raw decision
archive failed to seal after the timing comparison. The independent
sample uses the existing serial inference settings.

A separate audit checked how much evidence survives packet
construction on all 715 questions. The original full reader inputs
showed a searchable reference phrase on 178 questions. The
compact shared packet showed a phrase on 162, gaining six and
losing 22 relative to those inputs. Choosing the shortest
contiguous excerpt with the same matching vocabulary did not
change the counts. Reserving three original-reader excerpts
selected by the question added distinct sources within the same
character limit and left those counts unchanged. The phrase
comparison reuses the archived `groupmem-selection-fusion-20261208/measure.py`
diagnostic. Among the 133 prior misses with a consistent correct
archived candidate, the full historical inputs showed a literal phrase
on 33 and the shared packet on 30. A matching phrase measures availability
rather than the correctness of the surrounding relationship.

Offline artifacts are under
`bench-results/groupmem-local-verifier-20261210/`,
`bench-results/groupmem-local-verifier-witnesses-20261210/`, and
the three `groupmem-local-verifier-bank-*-20261210` directories.
No API calls are made by these experiments. For local inference,
use an isolated environment with MLX-LM and its compatible
dependencies. Place the pinned model in the replay's `model/`
directory.

```sh
run=bench-results/groupmem-local-verifier-witnesses-20261210
python -m examples.groupmem_local_verifier prepare \
  --dataset-dir groupmem-source --assets bench-results --output "$run"
HF_HUB_OFFLINE=1 python -m examples.groupmem_local_verifier score \
  --dataset-dir groupmem-source --assets bench-results --output "$run"
python -m examples.groupmem_local_verifier audit \
  --dataset-dir groupmem-source --assets bench-results --output "$run"
```

To select the independent cohort, use
`--holdout-from bench-results/groupmem-local-verifier-witnesses-20261210`
with `prepare` and a separate output directory. This excludes every
case in the sealed first sample before stratified sampling. The
independent cohort and the diagnostic reports are under
`bench-results/groupmem-local-verifier-holdout-20261210/`.

### Learn relation-sensitive evidence ranking without benchmark answers

This experiment learns lightweight ranking weights for overlaps between
the question and source clause, same-clause value types, explicit
actors, and publication scope. It mixes the ranking with the same
candidate prior in both the learned and fixed-weight comparisons.
The candidate bank combines the sealed dense rankings, contextual
event keys, and global lexical hits. Each reader packet starts from
the 475/715 run's evidence and can append up to ten original sources
within 1,600 additional tokens.

The initial archive proxy counted more correct first-place replies
after training, from 6,785 to 7,557 out of 10,400. Review found that the
positive replies already excluded messages ending as questions, while
the hard negatives did not. The strongest learned coefficient picked
up that distinction. The corrected test removes that formatting
feature and restricts both sides to non-question replies. Negative
sources are replies to a distinct earlier question in the same phase.
Selection prefers negatives of the same question type and role.
Each fold fits on three domains and evaluates held-out replies and
GroupMemBench questions in the fourth. On the corrected proxy, fixed
and learned scoring retrieved the first-place reply on 7,531 and
7,551 of 10,400 cases, respectively.

A separate calibration uses the annotated original turn IDs from
854 eligible text-only LoCoMo-Refined questions and 4,912 evidence-turn
comparisons. It omits reference answer text and uses exact evidence
message identifiers as source labels. Leave-one-conversation-out
tests put a labeled evidence turn first for 336/854 questions with
the fixed weights and 360/854 with learned weights. The transfer run
then fits on these external labels and applies the model unchanged
to GroupMemBench. It receives only the GroupMemBench question, asker,
and authorized source archive at ranking time.
[LoCoMo-Refined public dataset](https://github.com/mem-eval-suite/LoCoMo_refined/tree/887091190789e8d6760e70b9edd696539923dc4f/data/public)

Both versions replay all 715 GroupMemBench cases. Among the 68
historical errors with a missing searchable phrase in the original
reader, 28 have a matching source somewhere in the combined bank.
Reference phrases and earlier verdicts enter the analysis after the
candidate lists and reader packets are sealed.

| Source ranking | Source in top 100 | Source in top 26 | Phrase visible after packing |
| --- | ---: | ---: | ---: |
| Dense continuations | 14 | 2 | 1 |
| Contextual event keys | 18 | 14 | 9 |
| Prior fusion | 17 | 12 | 5 |
| Fixed relation weights | 21 | 12 | 5 |
| Learned from strictly matched archive replies | 21 | 9 | 4 |
| Learned from LoCoMo evidence turns | 20 | 10 | 5 |

The archive-trained route exposed three phrases on prior misses that
the event-key route missed. Two matched the requested maintenance
timing and the author’s explicit suggestion. The third described the
proposed normalization change, with adoption still unspecified in
that message. Neither learned route improved total phrase exposure
against event keys.

Preserving the event packet and using unused capacity added a learned
source on only one case for the archive-trained route and three for the
LoCoMo route, with no new phrase hits. Reserving an early slot for a
learned source changed every packet and moved the old-miss count from
9/68 to 10/68 for either learned route. Total new phrase exposure stayed
at 13 across 715 questions. These checks measure evidence coverage.
This experiment made zero model API calls. The verified best answer
score remains **475/715** and the budget balance remains CNY 7.244083.

The corrected archive-reply validation, rank lists, and packing audit
are under `bench-results/groupmem-relation-ranker-matched-20261210/`.
The external calibration and transfer artifacts are under
`bench-results/groupmem-locomo-transfer-20261210/`. Run the following
commands with the pinned local assets. The transfer directory must
contain the three published LoCoMo-Refined files in `dataset/`.

```sh
python -m examples.groupmem_labeled_evidence_ranker \
  --dataset bench-results/groupmem-locomo-transfer-20261210/dataset \
  --output bench-results/groupmem-locomo-transfer-20261210
python -m examples.groupmem_relation_ranker_trial prepare \
  --dataset-dir groupmem-source --assets bench-results \
  --output bench-results/groupmem-locomo-transfer-20261210
python -m examples.groupmem_relation_ranker_trial audit \
  --dataset-dir groupmem-source --assets bench-results \
  --output bench-results/groupmem-locomo-transfer-20261210
```

Use the corrected archive-reply output directory for the same prepare
and audit commands to fit from archive replies. The `complement` mode
uses either sealed ranking to reproduce its packing audit.

### Retrieve the previous plan and its proposed replacement together

The index keeps the background and proposed replacement from the same
original message. The background can explain why a plan no longer
works. The replacement can include several actions and conditions in
one paragraph or list. The index embeds each part and their combined
text in separate BGE keys. Results retain the original message and
scope. The reader sees the complete source. A proposal stays a proposal
outside the Room's authoritative decision state.

One index requires a replacement heading and a reference to a prior
plan. A second also accepts an inline transition with contextual
evidence of a problem. Across the four archives, the two indices
selected 70 and 176 messages, respectively. Of the 352 messages with a
published generation-time change annotation, the strict index detected
69 and the broader index detected 101. This overlap is a diagnostic.
The generation annotations were read only after ranking and packing
were sealed. Retrieval used the original bodies, channel, phase, and
topic. It used question text without reference answers or verdicts.

The 715-case replay preserved the complete frozen reader context.
Each arm could add up to ten originals and 1,600 tokens. The combined
route reserves one early search slot for the best revision document
when the question wording requests current or updated information.
The table reports new literal phrase visibility among the 68 prior
misses with a searchable reference phrase missing from their original
context. Twenty-three of these cases concern knowledge updates.

| Source policy | All 68 | Knowledge updates 23 |
| --- | ---: | ---: |
| BGE continuation messages | 1 | 0 |
| Contextual event keys | 9 | 5 |
| Revision headings and combined keys | 9 | 7 |
| Broader revision documents, same-source lexical control | 6 | 5 |
| Broader revision documents, background only | 12 | 9 |
| Broader revision documents, replacement only | 13 | 10 |
| Broader revision documents, combined keys | 13 | 10 |
| Event keys plus one strict revision document | 11 | 7 |
| Event keys plus one broader revision document | 13 | 9 |

The broader combined route retained all nine event-key hits and exposed
four additional phrases. Manual inspection found passages relevant to
each requested procedure: end-to-end instrumentation for a verification
drop-off, freezing report layout separately from source mapping, matching
a dashboard mapping to the registry before a soak, and isolating the
false-positive rule path before tightening thresholds. The registry
source appears in a risk discussion with a different phase label from
the question. The source language also includes proposals without an
explicit adoption message. Separately, a standalone revision ranking
surfaced the phrase “next maintenance window” in a load-check discussion
for a question about scheduling safety drills. Phrase visibility alone
does not establish the requested relationship.

The combined route changed the packed context on 159 questions. The
historical reader was incorrect on 67 and correct on 92 of those.
Holding the other answers fixed, even perfect outcomes on the changed
cases could yield at most 542/715. A fresh reader comparison is needed
to measure gains and regressions. This replay made zero API calls.
The verified full answer result remains 475/715. The current project
upper cost remains CNY 742.755917.

Sealed results are under
`bench-results/groupmem-revision-documents-joint-20261210/` and
`bench-results/groupmem-revision-discourse-joint-20261210/`.
Run the broader replay with the pinned local assets:

```sh
python -m examples.groupmem_revision_documents_trial prepare --discourse \
  --dataset-dir groupmem-source --assets bench-results \
  --output bench-results/groupmem-revision-discourse-joint-20261210
python -m examples.groupmem_revision_documents_trial audit \
  --dataset-dir groupmem-source --assets bench-results \
  --output bench-results/groupmem-revision-discourse-joint-20261210
```

Omit `--discourse` and use the strict output directory to reproduce
the heading-only comparison.

### Learn a decision-change ranking signal across domains

Each training pair contains an original message with explicit
replacement wording and a control from the same discussion, matched
by role, length, and time. The 176 pairs are selected without
evaluation questions or verdicts. A normalized mean of the paired
BGE embedding differences gives one change direction per fold. Each
fold trains on three domains and ranks the fourth. The query score
and change score must both apply to the same source segment before
the highest segment score is assigned to a message. The reader
receives only original messages.

| Retrieval policy | All 68 eligible misses with a new phrase | Knowledge-update 23 | At least one source from 11 prior diagnostic rescues |
| --- | ---: | ---: | ---: |
| BGE continuation messages | 1 | 0 | 0 |
| Similarity plus the learned change direction | 4 | 3 | 3 |
| Contextual event keys | 9 | 5 | 2 |
| Event keys plus one source from the learned direction | 9 | 5 | 2 |
| Event keys plus one broader revision document | 13 | 9 | 4 |

The top 1,500 messages per held-out domain contained 97 of the
352 retrospectively annotated change messages. Sixty-four were
outside the explicit training-pattern inventory. The stronger
event-key lane did not gain phrase coverage from a slot filled
by the learned direction. Generation annotations and
reference-assisted witnesses were consulted only after both the
rankings and sources were sealed. This experiment made zero hosted
calls. Its rankings and audit are under
`bench-results/groupmem-revision-probe-20261210/`.

### Select a reader for a fresh 715-question replay

The reader pilot uses 48 active cases across four domains, with eight
knowledge updates and four other questions per domain. It excludes the
reserved roster and four separately recorded pilots. All three
arms start with the complete audited MiniLM context. The first arm
keeps that context, the second adds original event sources, and the
third reserves one of those candidate slots for an original revision
document. The answer, judge, retry cap, and question formatting are
identical across arms. The reader and judge both use
`deepseek-v4-flash-0731`. The paired trial is capped at CNY 10.50.

| Pilot group | Ordinary MiniLM | Event sources | Event plus revision |
| --- | ---: | ---: | ---: |
| Knowledge updates | 22/32 | 20/32 | 19/32 |
| All active cases | 34/48 | 35/48 | 32/48 |

Compared with ordinary MiniLM, the revised arm rescued three and
regressed five (exact paired p = 0.727). It added 1,169 tokens per
case on average. The event arm gained one correct answer overall
and lost two on knowledge updates. The independent cohort contained
none of the previously diagnosed literal-phrase gains, so these
results describe the broader activation policy. The audit replayed
all 273 model responses, costing at most CNY 5.516706. The project
upper cost at pilot completion was CNY 750.686594.

The selection rule was frozen before the pilot completed. A follow-up
must gain at least three correct answers overall and at least one on
knowledge updates. Select the highest-scoring eligible policy.
Neither follow-up qualified, so the frozen full policy uses the
ordinary MiniLM reader. The complete replay rebuilds source selection,
original reads, local reranking, answers and verdicts. If a follow-up qualifies,
it recomputes its evidence using only the newly visible source IDs,
with the same 1,600-token addition limit. The 48 selection cases are
separately accounted for when reporting the remaining 667 questions.

The pilot and frozen decision are under
`bench-results/groupmem-revision-reader-pilot-20261210/` and
`bench-results/groupmem-best-current-full-20261210/`. The full replay
uses `examples.groupmem_minilm_full` with the sealed
`--selection` and the reconciled pilot `--budget-ledger`. Its upper
cost is CNY 64 under the CNY 850 project cap.

| Full replay group | Previous run | Fresh run |
| --- | ---: | ---: |
| Multi-hop | 128/182 | 122/182 |
| Knowledge update | 55/107 | 54/107 |
| Term ambiguity | 62/106 | 59/106 |
| User implicit | 35/49 | 36/49 |
| Temporal | 129/162 | 133/162 |
| Abstention | 66/109 | 60/109 |
| All questions | 475/715 (66.43%) | 464/715 (64.90%) |
| Outside the 48 selection cases | 441/667 | 432/667 |

The full replay reused the pinned candidate previews and reran
source selection, local reranking, answering, and judgment from
commit `5b53ea4`. Forty-six answers improved and 57 regressed
(two-sided exact paired p = 0.324). The evidence set changed
on 594 questions and the same passages were reordered on another
49. Of the 103 questions whose verdict changed, 91 had a different
passage set and seven had the same passages in a different order.
The 72 questions with identical ordered evidence moved from
53 to 52 correct. These are repeated runs of
the same MiniLM policy. The difference cannot isolate the effect of
source selection from the other stochastic stages.

The full evaluation cost at most CNY 41.066049, bringing the project
upper cost to CNY 791.752643 and leaving CNY 58.247357 under CNY 850.
The offline audit verified all 715 verdicts and 2,169 model responses,
including 24 answer retries. The older 470/715 reader is the baseline
embedded in `audit.json`. The table above compares the two MiniLM
runs using `comparison-archive.json` in the same result directory.

### Learn a deterministic original-source selector from two archived reads

The two MiniLM runs independently opened originals from the same
pinned previews. A lightweight pairwise ranker learns from preview
IDs requested by both readers. Originals requested by just one reader
are left unlabeled. The model compares these preferences against
unrequested previews in the same query. Each fold trains on three
domains and selects sources in the fourth. The reserved cases and
the previous 48-case selection pilot are excluded from training.
The ranker uses only archived requests and question-to-source
features. It does not use reference answers or judge grades.
[RankGPT ranking distillation](https://aclanthology.org/2023.emnlp-main.923/)

The recorded selectors and the local policies start from the same
prefix and use the original first-stage reader budget. The later
MiniLM evidence supplement is excluded from all arms in this audit.

| Preview-to-original policy | Shared requests recovered out of 5,436 | Final context has a rare phrase out of 297 |
| --- | ---: | ---: |
| Preview order | 1,247 | 147 |
| Fixed semantic and relation weights | 1,503 | 153 |
| Learn from high-ranked unrequested previews | 541 | 129 |
| Mix high-ranked and representative unrequested previews | 1,336 | 136 |
| Balanced learner as a correction to the fixed weights | 1,687 | 154 |
| Archived earlier model selection | 5,436 | 165 |
| Archived later model selection | 5,436 | 169 |

The high-ranked-only comparisons produced negative coefficients for
dense and lexical relevance in all four folds. Adding representative
unrequested previews and preserving the fixed score corrected much
of the ranking failure. The guided policy's shared-request gain over
the fixed control amounts to one additional question with a visible
reference phrase. The observed selections remain stronger than the
tested local ranker on this evidence measure. The two offline runs
are under `bench-results/groupmem-preview-consensus-20261210/` and
`bench-results/groupmem-preview-balanced-20261210/`.

A separate audit looked at the 194 questions answered incorrectly
by both whole-system replays. A reference phrase was discoverable
somewhere in the archive for 87. Of those, 30 already showed it in a
final reader context, 54 had no matching original in the shared
preview deck, two had an unopened visible preview for a matching
original, and one had a matching original with an excerpt omitting
the phrase. Nineteen knowledge-update and 17 multi-hop misses were
outside the common candidate deck. This diagnostic uses references
only after the original retrieval outputs are frozen. Phrase
visibility is a discovery check. It leaves semantic grounding and
the other 107 misses open.

### Repeat answers on two versions of the same retrieved evidence

The trial sampled eight questions per type from cases with different
passage sets across the two MiniLM full runs. It excluded the reserved
roster and the 48 full-policy selection questions. For each question,
the stored earlier and later contexts each received two fresh answers
and verdicts with unchanged prompts. The order was rotated by the
case digest. Each repetition generated its own answer and verdict,
including when the answer texts matched. All four arms use
`deepseek-v4-flash-0731` with the original 8,192-token answer limit.

The unit of analysis is the question. A case-level sign-flip test
compares each question's mean score across the two contexts. The
two comparisons within a question retain identical evidence.
The four cross-context comparisons use different evidence and share
some of the same draws. These are descriptive disagreement rates.
The sample represents changed-evidence questions, balanced across
types. It does not estimate benchmark-wide accuracy.

| Evidence | First read | Second read | Pooled |
| --- | ---: | ---: | ---: |
| Earlier MiniLM contexts | 26/48 | 28/48 | 54/96 |
| Later MiniLM contexts | 28/48 | 26/48 | 54/96 |

The fresh paired mean difference is zero (p = 1.0; case-bootstrap
95% interval −5.2 to +6.3 percentage points for later minus earlier).
On this sample the archived verdicts were 25/48 and 29/48.
With identical evidence, 12 of 96 repeat pairs disagreed in
correctness. With different evidence, 20 of 192 cross-context pairs
disagreed. The 21 within-context pairs with the same normalized
answer retained their verdict. These observations leave the
relative accuracy of the two evidence versions uncertain and
show that fixing the passages still leaves substantial run-to-run
variation. They do not attribute the earlier full-score gap.

The audit reconstructed all 387 successful model responses.
The trial cost at most CNY 7.485687. The project upper cost is
CNY 799.238330, leaving CNY 50.761670 under the CNY 850 cap.
The protocol, requests, and clustered results are under
`bench-results/groupmem-context-repeat-20261210/`.

### Expand preview candidates using vocabulary from separate discussions

The control interleaves query-only lexical, full-coverage BGE, and
contextual event retrieval outside the original preview IDs.
Feedback estimates term weights from the first 36 original previews.
A term needs support from at least two authors. One policy uses one
feedback model. Another estimates up to three models, each using
previews from one discussion topic and discounting words present in
the other early previews. Both feedback runs retain the query-only
hybrid lane. All policies preserve the first 64 original previews
and share each question's original preview budget and 110-item cap.
Reference matching happens after the 715 ranked decks are sealed.
[Relevance feedback and term weighting](https://trec.nist.gov/pubs/trec18/papers/uiuc.MQ.pdf)

| Policy | Bank at 240 on the 54 earlier misses | First 26 | Matching source in preview | Matching phrase shown |
| --- | ---: | ---: | ---: | ---: |
| Query-only hybrid | 22 | 7 | 6 | 2 |
| Hybrid with shared feedback | 21 | 4 | 3 | 1 |
| Hybrid with contrastive topic feedback | 20 | 4 | 2 | 0 |

Across all 715 questions with 297 searchable references, the original
preview lists had a matching original in 177 cases. The query-only
hybrid moved this to 181 by gaining 11 and losing seven. Its
preview text showed the phrase in 122 cases, compared with 123
originally. Each of the three variants offered at least one source
in three of the 11 previously verified rescue cases and the full
witness set in two. The original previews offered one of those
witnesses. The coverage and preview-text results favor improving
selection and excerpt display in the existing deeper bank. The
feedback policies remain experimental. This trial used no API calls.

Full ranked decks and source audits are under
`bench-results/groupmem-contrastive-previews-20261210/`.

### Rerank one deeper bank and display the best-scoring original excerpt

The follow-up uses the same 240-source hybrid bank and preview
budget for four comparisons. The first keeps the hybrid order.
The second scores original messages with the pinned MiniLM
cross-encoder. The third also scores up to two contiguous snippets
per message and takes the strongest score for ranking. The fourth
keeps that ranking and displays the original snippet when it
outscored the message view. The original message view is subject
to the pinned encoder's 184-token input limit. Every shown snippet
retains its original message ID and offsets. In all arms the leading
64 previews remain fixed.
[Passage score aggregation for document reranking](https://arxiv.org/abs/2105.09816)

The 54 diagnostic questions are the prior misses whose original
preview bank lacked a phrase-matching message. The separately
sampled cohort has 48 questions, eight from each question type,
drawn without prior verdicts from outside the diagnostic and the
reserved roster. Neither group supplies reference phrases or
verdicts to MiniLM. The inspection metrics measure candidate and
snippet coverage at the preview stage.

| Policy | Matching originals in the first 26 on 54 misses | Matching originals in previews | Matching phrases shown |
| --- | ---: | ---: | ---: |
| Query-only hybrid | 7 | 6 | 2 |
| MiniLM original-message view | 11 | 9 | 6 |
| MiniLM with original and window views | 11 | 9 | 6 |
| Same rank, show the best original window | 11 | 9 | 7 |

All arms had 22 recoverable literal matches in the complete bank.
On the 48 stratified questions, 18 had a searchable reference.
The query-only hybrid showed eight matches and each MiniLM arm
showed nine. Exact windows made six matching phrases newly visible
across the two cohorts relative to hybrid. Examples of new
phrases directly identify the emergency workflow scope, the retry
assertion, the teams aligning on KPI definitions, and the required
override sign-off. One example gives a partial normalization
prerequisite. A date match describes a condition for locking a date,
which still requires checking against the question's requested
posting event.

Reranking ran locally. The ranked previews and source audit are under
`bench-results/groupmem-window-preview-20261210/`. A targeted
reader trial used six questions with newly visible reference phrases and
twelve comparison questions sampled by type. Both arms ran the same DeepSeek
preview selector, original-message reader, MiniLM supplement, answer and
judge with matched settings and differing previews. The answer model was
`deepseek-v4-flash-0731`, with an 8,192-token budget and an empty-answer retry.

| Cohort | Original previews | Reranked windows | Gained | Lost |
| --- | ---: | ---: | ---: | ---: |
| Six selected visibility cases | 1/6 | 1/6 | 1 | 1 |
| Twelve stratified comparison cases | 9/12 | 9/12 | 0 | 0 |
| Total | 10/18 | 10/18 | 1 | 1 |

In five of the six visibility cases the selector opened a newly offered,
phrase-matching original. The answer gained one retry-assertion question
and lost one expected-posting-date question. Opening an original records a
selector action. The literal match alone does not establish that the
required evidence reached or supported the final answer. The pilot found
no net accuracy gain. The policy remains experimental.

The audit reconstructed all 110 successful model responses. This trial
cost at most CNY 2.046624, bringing cumulative upper cost to CNY 801.284954
and leaving CNY 48.715046 under the CNY 850 cap. The sealed protocol,
paired answers, usage and propagation audit are under
`bench-results/groupmem-window-preview-reader-20261210/`.



### Search complete discussion phases with reply and revision links

The earlier misses often have a useful phase anchor. Of 54 questions
whose matching original was missing from the preview list, 39 had a
match in one of the phases represented by the first 24 previews. Seven
had a match within three same-channel reply edges of those previews,
and two had a match in an explicitly named revision family. These are
post hoc reachability checks against literal phrases.

The prototype selects up to five complete phases from the same first
24 previews and exact phase names. A name shared across channels needs
an anchor in that channel. The ranked-original control combines BGE
original and event scores with distinctive question terms. The second
ranking adds distance to an anchored reply path and gives weight to an
explicit replacement on current-state questions. Only earlier,
same-channel reply parents are accepted. Replacement proposals remain
proposals. Both policies can interleave their results with the same
frozen hybrid bank and have up to 240 slots. The document-level and
passage-level comparison is informed by DAPR.
[Document-aware passage retrieval](https://arxiv.org/abs/2305.13915)

| Candidate policy | First 26 on 54 missed decks | First 100 | First 240 | First 26 across all questions |
| --- | ---: | ---: | ---: | ---: |
| Frozen query-only hybrid | 7 | 14 | 22 | 20 |
| Phase only | 6 | 14 | 21 | 19 |
| Phase with reply and revision ranking | 11 | 14 | 22 | 27 |
| Hybrid interleaved with phase only | 9 | 14 | 24 | 21 |
| Hybrid interleaved with phase, reply and revision ranks | 10 | 15 | 24 | 27 |

The selected phases still contained a match in 34 of the 54 cases.
The last mixture added three and lost one at 240 on this cohort.
Across all 715 cases its first 240 added 15 matching cases and lost
eight. In the first 26, knowledge-update matches moved from 9 to 16
on 107 questions, with seven gains and zero losses. Multi-hop matches
moved from five to six on 182 questions, with three gains and two
losses. Among the 60 reserved questions the first 26 stayed at one
match. The counts concern searchable originals outside the frozen previews.
A retrospective route based on existing question wording activated on
162 questions that asked about current state without an earlier-state cue.
At rank 26 it matched the unconditional mixture’s 27 hits. Against
query-only hybrid it gained seven cases without losing any. All seven
additional hits were on knowledge-update questions. The reserved cohort was flat under this
route. Reference answers and stored verdicts were read after the rankings
were sealed. These runs made zero model API calls.

A matched follow-up ran the same pinned MiniLM message-and-window
scoring over the 240-source query-only bank and the 240-source mixed
bank. It kept the first 64 previews and the original per-question
preview budgets on both arms.

| Cohort | Matching originals offered, hybrid → mixed | Matching text shown, hybrid → mixed |
| --- | ---: | ---: |
| 54 diagnostic questions | 9 → 10 | 7 → 6 |
| 48 stratified comparison questions | 13 → 13 | 9 → 9 |

The complete bodies of the two additional diagnostic originals
state the requested changes. One changes the August 8 slot to calibration and moves validation to
August 9–10. The other changes the source used to reconcile Line 3.
Both visible excerpts described the earlier plan or the reason for
the change. Neither displayed the replacement action.

A final local check leaves all source IDs, their order, and the first
64 excerpts intact. When a current-state request retrieves a source
whose preview ends before an explicit replacement, the renderer tries
an exact excerpt of the replacement under the same token ceiling.
It preserves provenance by changing only character offsets in the
original message. This brought the mixed bank from six to eight
visible matches on the 54 diagnostics and recovered both action
excerpts above. The original bank stayed at seven matches with the
same renderer. Both runs stayed at nine on the 48 stratified
questions. The two new excerpt hits were selected for diagnostic
review and do not establish an end-to-end score gain.

The reproducible comparisons are `examples.groupmem_phase_branch_trial`
and `examples.groupmem_transition_preview_trial`. The sealed rankings,
reachability check, query-route analysis, and preview audits are in
`bench-results/groupmem-phase-branch-disambiguated-20261210/`. All
stages used zero API calls. The published benchmark policy continues
to be the verified 475/715 MiniLM replay on `main`.


### Search for an unresolved relationship from a witnessed source

The ten archived answer streams left 25 multi-hop questions without a
consistently correct answer. Eleven reference answers specified a
calendar day. Each of those eleven days was available, literally or
after resolving a date expression from the message timestamp, somewhere
in the historical answer packet. Five named a recognized phase or topic,
and all five also had a date match in that scope. A date value in a
source does not establish the event it refers to. Of the other fourteen
questions, the historical packet displayed a rare literal reference
phrase on two. For example, the historical packet explicitly said that
IT should deploy the discharge-screen link by Friday in a July 30
message, but the reader answered August 8. A July 27 message also
explicitly said the canonical fingerprint was due Tuesday, and the
reader answered July 28. On a different question, the matching date
appeared on an HRIS formatting task and gave no date for the requested
alignment meeting. This check reads the references after reconstructing
the original packets and runs without API calls.

The controlled reader starts with the exact full MiniLM packet. The
ordinary extension searches the scoped archive with the question. The
second extension first shows the planner a bounded set of originals from
that packet and the ordinary search. The planner supplies a short query
for a missing relationship and a verbatim witness in one advertised
original. If it cannot anchor a search, both extensions use the ordinary
results. The new query can name a nearby relationship that should rank
lower. BGE scores the original query and the new query and lowers scores
where the confusable relation matches better. The candidate list merges
direct results with results from the witnessed source's recorded phase.
The validated planner response is a search input. Only canonical original
messages are appended to the final reader. This uses the search and
review alternation from work on multi-step retrieval.
[Interleaving retrieval and reasoning for multi-step questions](https://arxiv.org/abs/2212.10509)

The three arms are a fresh read of the complete archived evidence,
the question-only extension, and the witnessed follow-up. Both extension
arms preserve the complete archived evidence with the same additional ten
originals and 1,600-token limits. The 48-question sample includes 24
multi-hop, twelve knowledge-update and twelve temporal questions, drawn
without saved verdicts. The reserved 60, the recent supported-packet
cohort, and the 54 known preview misses were excluded. The pinned answerer
and judge are `deepseek-v4-flash-0731`, with an 8,192-token answer budget
and empty-answer retry. The primary comparison is witnessed follow-up
against the question-only extension on the 24 multi-hop questions.

| Cohort | Fresh original packet | Question-only extension | Witnessed follow-up |
| --- | ---: | ---: | ---: |
| Multi-hop | 19/24 | 20/24 | 19/24 |
| Knowledge update | 9/12 | 7/12 | 6/12 |
| Temporal | 9/12 | 10/12 | 10/12 |
| All | 37/48 | 37/48 | 35/48 |

The witnessed follow-up gained one and lost two on multi-hop against
the question-only extension (two-sided exact paired p = 1.000), and
gained four and lost six overall (p = 0.754). The 48 plans all passed
the source check, and their final evidence packets differed from the
question-only extension in all 48 cases. The question-only and witnessed
extensions averaged 1,134.5 and 1,151.2 additional evidence tokens.
Neither exposed a new literal reference phrase on the five searchable
questions where the original packet lacked one. One multi-hop regression
described the absence of an actual closure in response to a question
about the expected closure, although the planned date and conditions
were also mentioned. These results keep the follow-up experimental.

The audit replayed 342 responses. The trial cost at most CNY 6.269658,
with cumulative upper cost CNY 809.973743 and remaining budget
CNY 40.026257. The verified full result remains 475/715. The evidence
availability check, sealed trial and exact paired comparison are under
`bench-results/groupmem-missing-relation-20261210/`.


### Bind a calendar expression to its original event and actor

The event calendar stores the original message, clause and expression
character offsets alongside the resolved day, any explicit adjacent
clock, and the relation to the day. A “before” deadline keeps its
operator. Relative days are resolved from the original message's clock.
An event hour requires an explicit clock in the source text. The reader
can inspect the exact event clause to distinguish different tasks in a
single message.

The matched comparison ranks the same dated clauses already displayed
in the historical MiniLM packet. It compares lexical ranking, MiniLM
on the original clause, MiniLM with the date masked, and scoring that
also considers the event type. A fifth arm uses the shortest dependency
path from the calendar phrase to a verb. It scores that verb and its
local arguments with the same MiniLM model, retaining the predicate's
original offsets. If a parse cannot find a governing verb, the reader
uses the clause scores. On a local check it correctly linked “Monday”
to filing and “Friday” to launching. In a nearby wording, it tagged
“closes” as a noun and left the corresponding date at the fallback.
[Syntactic dependency paths in temporal question answering](https://arxiv.org/abs/1703.05851)

| Same displayed clauses | Top value on all 260 | Historical misses, out of 74 | Reserved cohort, out of 18 |
| --- | ---: | ---: | ---: |
| Lexical | 154 | 27 | 11 |
| MiniLM with the original date | 149 | 29 | 11 |
| MiniLM with the date masked | 143 | 25 | 10 |
| Masked score with calendar relation | 150 | 27 | 10 |
| Governing predicate and its arguments | 152 | 34 | 14 |

The values were scored after ranking. The dependency arm gained four
and lost one on the 18 reserved cases. Manual inspection found several
correct bindings, including the precise calibration start time and the
platform's boundary-confirmation deadline. It also found one mix-up
between requests to confirm autoclave cycles made by different people.
Among the eleven calendar-bearing multi-hop questions without a
consistently correct archived answer, only three had a matching top
value in the dependency arm, compared with two in the lexical arm.
These counts measure value retrieval and support separate reader testing.

An independent search over 82,192 original date bindings compared
lexical retrieval and a route that also used the requested scope and
calendar relation. It excluded calendar expressions already displayed
to the historical answerer. At eight results, the two routes returned a
matching calendar day on 94 and 110 of 260 questions. However, 251
questions already had that day somewhere in their displayed clauses.
The stronger search found two of the remaining nine days. Manual review
verified that both new snippets mentioned the requested action.

The offline comparisons used zero API calls. `groupmem_event_time_trial`
runs with the pinned local MiniLM and optional spaCy 3.8.11 plus the
English small pipeline 3.8.0 for dependency extraction. The local parser
artifact is fingerprinted. `groupmem_calendar_retrieval_trial` ranks the
scoped archive. The sealed local results are under
`bench-results/groupmem-event-time-syntax-20261210/` and
`bench-results/groupmem-calendar-retrieval-sealed-20261210/`.

The reader follow-up uses 36 separately sampled cases with disagreement
between the top lexical and dependency date values. It includes 18
multi-hop and 18 temporal questions and excludes the reserved cases,
the recent witnessed-follow-up sample, and the known multi-hop failures.
Each DeepSeek arm sees the complete original packet. The two annotated
arms receive the same format of up to two scoped date values and their
verbatim clauses from the original packet. References enter only the
judge. The matched trial caps are CNY 5.00 for the run and CNY 850
for the project.

| Cohort | Fresh original packet | Lexical date notes | Dependency date notes |
| --- | ---: | ---: | ---: |
| Multi-hop | 12/18 | 14/18 | 12/18 |
| Temporal | 12/18 | 13/18 | 14/18 |
| All | 24/36 | 27/36 | 26/36 |

Against a fresh read of the original packet, lexical notes gained five
and lost two (paired two-sided p = 0.453). Dependency notes gained six
and lost four (p = 0.754). Dependency versus lexical gained four and
lost five (p = 1.000). The archived original answers to this sample
scored 27/36. These scores apply to questions on which the two rankings
disagreed. The notes added 174.9 lexical and 170.8 dependency tokens per
question, with every original passage retained. Both date-note readers
remain experiments.

`groupmem_calendar_reader_trial` replayed all 186 verifiable response
records. The run cost at most CNY 4.772769, bringing cumulative upper
spend to CNY 814.746512 with CNY 35.253488 remaining. The sealed
reader comparison is under `bench-results/groupmem-calendar-reader-20261210/`.


### Organize original actions and compare linked records during answering

A question-independent index processes all 120,000 original messages
with the pinned local parser. Its 496,085 action records retain exact
character offsets for the clause, predicate, actor and object, with
source and timestamp. First-person singular wording resolves to the
message author. A separately named actor remains the actor named in the
clause. The action record also retains cues for conditional, negative,
proposed or changed wording. Links connect same-channel replies that
share a predicate or object wording, rare exact artifact references,
and specific shared object words in the same discussion or revision
family. The links carry original message IDs and do not assign Room
decision authority. This follows the use of relational extraction with
original context in OpenIE and structure-assisted retrieval.
[Open information extraction survey](https://arxiv.org/abs/1806.05599) · [HippoRAG 2](https://arxiv.org/abs/2502.14802)

The all-715 offline comparison preserves the full historical MiniLM
reader evidence and evaluates each route under the same ten-message
and 1,600-token additions limit. It compares the pinned original
retrieval bank, the clause index, the indexed graph, and mixtures. The
following counts are questions with an additional original containing
a searchable reference phrase. The references enter only the audit.

| Policy | Within 26 on all 715 | Within 120 | In the reader additions |
| --- | ---: | ---: | ---: |
| Original-message control | 18 | 43 | 8 |
| Action clauses | 17 | 43 | 11 |
| Action clauses and links | 17 | 41 | 9 |
| Mixed control and action clauses | 21 | 48 | 11 |
| Mixed control and linked actions | 19 | 51 | 12 |

On the 68 historical misses with a searchable phrase outside the reader,
the mixed graph increased top-26 matches from ten to eleven and added
one more match after packing. On 60 reserved questions the top-26 count
rose from one to two and the two mixtures packed zero. These are
source-availability counts. The local ranks and graph proof records are
under `bench-results/groupmem-action-graph-20261210/evaluation/`.

The reader pilot compares the fresh original packet, linked verbatim
clauses, and the same linked clauses with their actor, action, object
and status fields displayed. Both link arms receive identical original
messages in the same order. The complete original packet stays in
all arms. The added originals and notes together fit under the same
1,600-token cap. Both link arms use one validated pair with evidence
visible for both endpoints. Admission requires a question-term match
at both endpoints and the named discussion scope when present.

The qualified pool contains 125 cases. The pilot draws sixteen cases
each for multi-hop, knowledge update, and term ambiguity without using
the saved verdicts. The reserved cases and the two recent calendar
and missing-relation samples were excluded. The 48 selected cases
include 45 original reply links and three same-scope object links.
The answerer and judge are `deepseek-v4-flash-0731`. The primary contrast
is displaying the action fields versus displaying the same linked clauses.

| Question type | Original reader | Linked quotes | Same quotes with action roles |
| --- | ---: | ---: | ---: |
| Multi-hop | 11/16 | 12/16 | 12/16 |
| Knowledge update | 7/16 | 7/16 | 4/16 |
| Term ambiguity | 8/16 | 6/16 | 8/16 |
| All | 26/48 | 25/48 | 24/48 |

With the quotes held fixed, displaying the fields rescued five answers
and regressed six (two-sided exact paired p = 1.0). Against the original
reader, linked quotes rescued four and regressed five. Displaying action
fields rescued three and regressed five. The two supplements averaged
926.8 and 990.4 additional tokens respectively. In the 27 cases with a
searchable reference phrase, the original packet displayed one on 17.
The linked quotes added none. This check counts verbatim matches and
leaves other forms of support unmeasured.

The pilot did not warrant selecting a new full policy. Its 48 cases test
admitted links and describe that population. The audit replayed and
verified all 274 model responses and saved request receipts. The run
cost at most CNY 5.743932, leaving CNY 29.509556 under the CNY 850 project
cap. The sealed protocol, witnesses, paired answers, audit, and usage
are in `bench-results/groupmem-action-reader-qualified-20261210/`.

### Check unsupported answers with independent original-source review

The retained MiniLM full run answered 66 of the 109 abstention cases
correctly. Of the 43 misses, 42 gave a concrete reply under the existing
insufficiency detector. The intervention preserves the ordinary answer
unless the reviewer identifies a missing relationship using a verbatim
quote. A second reviewer searches the same messages for a valid defense
of the original answer. Each reviewer receives the question, asker,
and displayed original message bodies. The gold answer goes only to
the unchanged judge after an answer is replaced.

A pilot sampled 18 abstention questions and 72 answerable questions
whose original reader gave a concrete answer. It excluded the reserved
cases and 18 abstention cases reviewed during diagnosis. The ordinary
reader and the two-review policy scored 2/18 on the abstention sample,
and the first review alone scored 3/18. All three arms scored 57/72
on the answerable sample. The first reviewer flagged 16 cases, but
only one had both a verifiable quote and its professed exact shared
phrase. The second reviewer retained that answer.

The pilot failed the preregistered advancement threshold. The
check audited all 92 responses. Its upper cost was CNY 2.088057.
The sealed results are in `bench-results/groupmem-answerability-gate-20261210/`.

The follow-up reused the blinded reviewer responses and accepted an
exact shared phrase or at least two shared content terms. Twelve
witnesses passed the new binding. On the same 90 cases the first review
alone rescued three abstentions and regressed seven answerable cases.
The two-review policy rescued zero and regressed one answerable case.
Neither passed the advancement criterion. The 25 newly generated
responses audited at CNY 0.684780 before discounts.
The results are in `bench-results/groupmem-answerability-grounding-20261210/`.

### Recheck source disagreements before abstaining

The replay found 48 cases where the archived MiniLM answer was concrete
and at least one of three independently run readers said the evidence was
insufficient. The trigger uses their answers and leaves case categories
and verdicts to evaluation. The same reviewer checked either the original
evidence or that evidence plus up to 1,700 tokens of source excerpts from
the alternative runs. Added evidence was available in 36 cases. A
replacement required a verified quote from a visible original.

| Subset | Original answer | Review original evidence | Review with added sources | Both reviewers agree |
| --- | ---: | ---: | ---: | ---: |
| Abstention | 4/18 | 9/18 | 9/18 | 8/18 |
| Answerable | 16/30 | 15/30 | 14/30 | 15/30 |
| All triggered | 20/48 | 24/48 | 23/48 | 23/48 |
| Outside pilot and diagnosis | 17/35 | 18/35 | 17/35 | 17/35 |

The best arm rescued five abstention questions and falsely rejected
one correct answerable question. The source cited for that rejection
explicitly contained the deadline, expressed as Friday end of day.
The run failed the no-regression condition. Additional excerpts did
not improve abstention over the same reviewer on the original packet.
The audit verified all 108 model calls at CNY 4.982721 before discounts.
See `bench-results/groupmem-contrast-abstention-20261210/`.

The follow-up preserves a deadline when the reviewer's own witness repeats
its date or weekday. Replaying that guard over the development responses
retained the five abstention gains (4/18 to 9/18) and restored the
answerable score to 16/30. The guard blocked two proposed replacements.

An independent comparison used the fresh 464/715 archive as its
baseline. It excluded every original disagreement case, the earlier
pilot and the cases read during diagnosis. Of the 27 new activated
cases, abstention improved from **3/14 to 8/14**. The 13 answerable cases
stayed at **4/13**. Five answers improved and zero regressed (two-sided
exact paired p = 0.0625). No cited date triggered the guard in this
independent cohort. The result supports the recheck on these selected
cases. A fresh end-to-end replay would be needed to estimate a full score.

The audit reconciled all 40 responses. The run cost at most
CNY 1.472778, bringing the project to CNY 829.718780 against the
CNY 850 cap. The sealed results are in
`bench-results/groupmem-contrast-abstention-repeat-20261210/`.

### Verify delivery and isolate question-specific supporting passages

The delivery audit replays every saved selector, answer, and judge response
from the 18-question window pilot. It reconstructs each exact answer request,
checks the saved context hash, and resolves displayed source bodies against
the scoped canonical archive. References are used after the context hashes
are sealed. All 181 originals opened by the earlier reader and all 191
opened by the window reader reached their corresponding answer requests.
All five matching originals selected from the new previews arrived with the
literal clue intact. Four of those five originals were absent from the
original arm's final context. Six window-arm packets displayed a rare
reference phrase across all 18 cases, compared with two in the earlier arm.
Both arms still answered ten questions correctly.

Among the inspected cases, the model omitted the named Ops and Reliability
sign-off despite receiving the message that states it. Another answer
combined the directly stated Ops, IT, and Planning list with additional
teams mentioned in adjacent discussions. An unrelated discussion reused
the reference date in a conditional statement about locking a date.
The exact-match audit locates candidate clues. The source, requested
relationship, and answer need separate checks.

The same check covered both archived 715-question runs. Every selected
original was present in both answer streams. Both runs missed 194 questions.
Of the 87 shared errors with a searchable reference phrase, neither answer
packet contained a match on 57, exactly one did on three, and both did on
27. Of 34 shared knowledge-update errors with searchable references, 13
had a visible match in both packets. Of 25 such multi-hop errors, six had
matches in both. These counts help separate missing evidence from cases
where the reader also needs to resolve scope, revision, or a missing hop.
The matching metric does not assign the cause of any individual error.

The replay uses `examples.groupmem_reader_delivery_audit`, with `--full`
for the 715-question streams, and writes to
`bench-results/groupmem-reader-delivery-20261210/`. It made zero API calls.

The follow-up compares two fresh answers from the same available evidence.
Both use the same DeepSeek answer and judge settings. The supported-packet
arm asks for up to six original message IDs, with verbatim witnesses for
what the messages contribute. It can keep a direct source, a connecting
fact, an explicit open issue, or a competing decision. Only exact body
quotes from the supplied originals are accepted. The answerer reads the
selected message bodies, with the full packet as fallback if the selection
is invalid or empty. The baseline answerer reads the unmodified packet.
The sealed cohort has six visibility diagnostics and 30 separately sampled
comparison questions, five of each type. Reports treat the 30 comparison
cases as the primary cohort. Reference answers enter only the judge.
The matched trial caps are CNY 9.50 for the run and CNY 850 for the project.

| Cohort | Full packet | Supported packet | Gained | Lost |
| --- | ---: | ---: | ---: | ---: |
| 30 stratified comparison cases | 24/30 | 18/30 | 0 | 6 |
| Six visibility diagnostics | 1/6 | 0/6 | 0 | 1 |
| All cases | 25/36 | 18/36 | 0 | 7 |

The paired exact two-sided p-value is 0.03125 on the stratified cohort.
The smaller packets saved 5,845.1 source tokens per question on average.
Three cases fell back to the full packet. The seven regressions span four
question types, including two updates and two term ambiguities. Each
regression had at least one verified verbatim witness, so quote validity
alone was an insufficient gate for removing the surrounding evidence.
This variant stays on the experiment branch. The verified full benchmark
score remains 475/715.

The audit verified all 175 model response records. The trial cost at most
CNY 2.419131, bringing the cumulative upper cost to CNY 803.704085 and
leaving CNY 46.295915. The prompts, cost records and separate cohort results
are in `bench-results/groupmem-supported-packet-20261210/`.

### Compare listwise reranking at a fixed candidate budget

The local experiment uses the publisher's Jina reranker v3 MLX port.
It presents 48 candidate originals from the event and dense banks and
includes the revision bank whenever the question asks about a current
or updated plan. The prior interleaves the banks to reserve candidates
for each route, then puts them in reciprocal-rank order. The model
scores exactly the same candidates in prior and reversed order. The
two model rankings can be fused with each other or with the starting
prior. No generated answer enters reranking. The reader packet keeps
all frozen passages and uses the same ten-original, 1,600-token
supplement budget. Jina is used only as an offline research comparator.
[Publisher's model and license](https://huggingface.co/jinaai/jina-reranker-v3-mlx/tree/1d19fe38ae4e6658221479747c1152d6136dd6ab)
[Listwise reranking paper](https://arxiv.org/abs/2509.25085)

The protocol freezes 68 evidence-gap cases and 48 other cases drawn
by type without using their saved verdicts. Before scoring, a
separate comparison checked whether an earlier topic-bank channel
adds evidence at the same 48-candidate limit. The topic bank covered
64 of the evidence-gap cases. Both variants contained a matching
source on 17 of these 64. Adding the topic lane gained one and lost
one. At 26 candidates the counts were 15 without the lane and 11
with it. The topic lane comparison used source references only after
the pools were constructed. A matching reference phrase measures
evidence coverage.

The local scoring run completed all 116 cases. The 48-source pool
contained a matching original on 18 of the 68 evidence-gap cases.
All comparisons below kept the same 1,600-token supplement limit.

| Evidence ranking | Matching originals at rank 26 | New phrases packed for the reader |
| --- | ---: | ---: |
| Global event control | 14 | 9 |
| Same 48-source pool, initial order | 16 | 12 |
| Jina, initial order | 18 | 15 |
| Jina, reversed order | 18 | 16 |
| Fuse the two Jina orders | 18 | 16 |
| Fuse both Jina orders with the initial rank | 17 | 14 |

The two-order fusion added four cases and lost none against the
matched initial pool. The top-ranked source depended on presentation
order for 61 of 116 questions and the top-ten membership changed in
all 116. Three of the 48 stratified cases had an unseen searchable
reference phrase. The candidate pool contained none of the three.
This limits what the stratified sample can establish about better
evidence coverage. The local ranking result does not supply new
answer scores.

The sealed plan, candidate-pool audit, and local rank records are
under `bench-results/groupmem-listwise-20261210/`. No hosted model
calls are made by this runner. Set up an isolated environment with
the Team benchmark dependencies and the publisher's MLX dependencies.
Place the pinned model files in `model/` under the output directory.
The runner checks the model file hashes before importing the adapter.

```sh
run=bench-results/groupmem-listwise-20261210
python -m examples.groupmem_listwise_trial plan \
  --dataset-dir groupmem-source --assets bench-results --output "$run"
python -m examples.groupmem_listwise_trial audit-pool \
  --dataset-dir groupmem-source --assets bench-results --output "$run"
HF_HUB_OFFLINE=1 python -m examples.groupmem_listwise_trial rank \
  --dataset-dir groupmem-source --assets bench-results --output "$run"
python -m examples.groupmem_listwise_trial audit \
  --dataset-dir groupmem-source --assets bench-results --output "$run"
```

### Check listwise evidence with a fresh DeepSeek reader

The paid replay used 18 archived misses where the 48-source pool
contained an unseen searchable phrase, plus 12 questions sampled
by type from the stratified cohort without using their earlier
verdicts. Both arms used the pinned DeepSeek V4 Flash reader and
judge, the historical full reader's exact asker formatting, and
the same preserved original evidence. One arm supplemented it
with global events and revision documents. The other used the
two-order Jina ranking. Each arm could add up to ten original
messages and 1,600 tokens. Mean additions were 1,282.1 and
1,275.1 tokens, respectively.

| Cohort | Historical result | Revision and event supplement | Listwise supplement |
| --- | ---: | ---: | ---: |
| Evidence-gap diagnostic | 0/18 | 4/18 | 5/18 |
| Stratified cases | 9/12 | 9/12 | 11/12 |
| Combined sample | 9/30 | 13/30 | 16/30 |

The fresh paired comparison gained four and lost one according to
the pinned judge (exact two-sided p = 0.375). The 18 diagnostic
cases were selected using prior errors and evidence availability.
The historical result is included for context. Its answers were
not generated in this pairing.

Manual inspection confirmed a correction from “Completed” to
“Detected” and a second correction that named source-to-tag logic
and exceptions. It also confirmed a regression that dropped the
condition requiring verified shopfloor logs before freezing timing.
One other answer received a positive verdict after omitting the
requested fallback-eligibility flag. In the other disputed
comparison, both responses mentioned data gaps and timestamp
consistency, and the rejected response contained extra details.
The official verdicts remain in the saved results. These examples
limit the interpretation of the three-case net change.

The audit independently replayed all 118 saved responses. Upper
cost was CNY 2.413971, bringing cumulative upper cost to CNY
745.169888 and leaving CNY 4.830112 of the CNY 750 cap. The full
benchmark reference remains 475/715. The matched replay and cost
ledger are under `bench-results/groupmem-listwise-answer-20261210/`.

```sh
python -m examples.groupmem_listwise_answer_trial audit \
  --dataset-dir groupmem-source --assets bench-results \
  --output bench-results/groupmem-listwise-answer-20261210
```

### Separate the discussion title from the requested detail

This full offline replay chooses up to three project topics using
explicit phase or topic names and votes from already opened sources
and the stored event ranking. Each selected topic admits its complete
source history, excluding originals already opened or displayed. One
query retains the exact question. Another removes only contiguous
titles of the topic being searched and keeps the question intact when
too little content would remain. The matched variants use the same
BGE model, source vectors, topic pools and packing budget. A second
comparison scores previously indexed event excerpts in those same
topic pools and still delivers complete originals.

The rankings for all 715 questions were sealed before examining
reference phrases. Of 68 earlier misses with a searchable phrase
absent from the frozen evidence, 50 had at least one matching
unseen original in the selected full topics. Removing a title
changed at least one topic query on 336 questions, including 33 of
those 68. The table measures the availability of reference phrases
in the source ranks and in the context prepared for the reader.

| Retrieval policy | In first 100 on 68 prior misses | In first 26 | Packed |
| --- | ---: | ---: | ---: |
| Global contextual event keys | 18 | 14 | 9 |
| Full question in the selected topics | 13 | 2 | 0 |
| Title removed in the selected topics | 13 | 2 | 1 |
| Global events interleaved with full-question topic results | 19 | 11 | 8 |
| Global events interleaved with title-stripped topic results | 19 | 12 | 9 |
| Full question against topic event keys | 18 | 12 | 9 |
| Title removed against topic event keys | 16 | 10 | 6 |
| Global events interleaved with title-stripped topic event results | 18 | 14 | 8 |

The first mixture using title removal surfaced a proposal to
normalize legacy sensor data before revalidating failure signals.
It displaced the earlier event-key result for a scheduling change.
The full-question topic event search surfaced a July 24 reference
for delivering a cycle-time validation update. The question asked
when the variance was originally flagged. This match therefore
does not establish the requested date. Across all 715 cases, the
best of the topic mixtures surfaced twelve new phrases, compared
with thirteen for global contextual events alone. The ranking
comparisons give no basis for adopting a new default.

No answer generation or model API calls were made during this
replay. The full answer reference remains 475/715 and the recorded
remaining budget is CNY 7.244083. The scope inventory and replay
are under `bench-results/groupmem-scope-event-residual-20261210/`.
Omit `--event-spans` and use a separate output directory to run only
the original-message comparison.

```sh
run=bench-results/groupmem-scope-event-residual-20261210
python -m examples.groupmem_scope_residual_trial rank --event-spans \
  --dataset-dir groupmem-source --assets bench-results --output "$run"
python -m examples.groupmem_scope_residual_trial audit \
  --dataset-dir groupmem-source --assets bench-results --output "$run"
```

### Generate search queries from the original archive

This offline comparison adds a source-key view to the existing
Technology archive. The local Apache-2.0 doc2query T5 checkpoint
generates one bounded greedy query per original message from its body
alone. The generation stage sees all 30,000 originals before the
GroupMemBench questions are loaded. The local Apple Silicon run
produced 23,007 distinct keys in 443.6 seconds. The generated keys
are used only for retrieval. The reader packet carries original
messages and their source IDs. The model and tokenizer files are verified
against the published revision.
[Document expansion by query prediction](https://github.com/castorini/docTTTTTquery) ·
[Pinned doc2query checkpoint](https://huggingface.co/doc2query/msmarco-t5-small-v1/tree/eb04306040c87ff35caa4c87078dfd94a6b7b64e)

All first-stage comparisons search the same authorized corpus.
The lexical control indexes original body and discussion metadata.
Other views add the full generated query, only its repeated terms,
or only its new terms. The dense comparison embeds distinct
generated keys once and preserves the original ID for every
matching source. A context-augmented view adds recorded channel,
phase, topic, and role to distinguish similar generic questions.
Alternating an additional lane with the event-key order tests whether
it contributes evidence at the same 26-candidate packing cutoff.
Reference answers and earlier verdicts are consulted only in the
audit after the ranking artifacts are sealed. The candidate filter
excludes originals already shown to the reader. A separate source
resolution check on the frozen 715-question input found every opened
source fully represented in its corresponding reader context.

The audit replayed all 213 Technology questions. Among the 18
historical errors with a searchable reference phrase missing from
the reader context, the table counts original messages that contain
a matching phrase.

| Source search | In first 240 | In first 26 | Packed |
| --- | ---: | ---: | ---: |
| Original lexical index | 6 | 1 | 0 |
| Add full generated query | 6 | 1 | 0 |
| Add only repeated terms | 6 | 1 | 0 |
| Add only new terms | 6 | 1 | 0 |
| Original dense bank | 7 | 0 | 0 |
| Generated keys, dense | 0 | 0 | 0 |
| Generated keys with discussion metadata, dense | 4 | 1 | 1 |
| Global event keys | 7 | 7 | 5 |
| Event keys plus original lexical search | 10 | 6 | 4 |
| Event keys plus expanded lexical search | 10 | 6 | 4 |
| Event keys plus contextual generated keys | 8 | 6 | 4 |

The full generated field changed the original lexical order on all
213 questions. It gave the same evidence coverage at each reported
cutoff. The one Technology miss covered by contextual generated
keys was already covered by event keys. In a separate source-only
probe of 384 conversational questions linked to direct replies, the
matched lexical baseline recovered 233 replies at rank 26. The full
generated query moved that count to 237, repeated terms to 236,
and new terms to 232. This measures reply retrieval. Those changes
did not transfer to new phrase exposure in the benchmark.

The experiment uses one predicted query per source. The checkpoint
card describes a larger multi-query recipe. These results leave the
one-query configuration outside the default and establish no new
answer score. The project made zero API calls during this replay.
The verified full benchmark reference remains 475/715. The recorded
budget balance remains CNY 4.830112.

The local index and rank replays are in
`bench-results/groupmem-doc2query-20261210/`. Use the pinned model
files under `model/` and an isolated environment with the benchmark
dependencies and compatible PyTorch and Transformers versions.

```sh
run=bench-results/groupmem-doc2query-20261210
HF_HUB_OFFLINE=1 python -m examples.groupmem_doc2query \
  --dataset-dir groupmem-source --output "$run" --domains Technology
python -m examples.groupmem_doc2query_trial rank \
  --dataset-dir groupmem-source --assets bench-results --output "$run" --domains Technology
python -m examples.groupmem_doc2query_trial audit \
  --dataset-dir groupmem-source --assets bench-results --output "$run"
```

### Read the reason for a changed plan

A participant can explain why a plan needs to change before anyone
approves it. The change-brief index keeps that participant's whole
message, including any reservation, with the speaker, time, and
conversation scope. It indexes a reason together with a change cue,
then ranks matching originals by subject overlap, discussion and
dense retrieval rank. The ordinary state writer still requires
evidence of a settled choice. A request for a decision cannot settle
the choice, and a historical ingestion batch cannot see active heads
dated later than its first message in the same scope.

Replaying the 200 previously saved numbered writer proposals admitted
four initial states, down from five. The excluded record asked someone
to deliver an approve/hold decision by Thursday. Both versions admitted
zero replacements. On the separate 16 previously hand-reviewed decision
witnesses, a source-only search indexed ten and placed eight in the top
three. Those diagnostic witnesses informed the design and were excluded
from both answer comparisons below.

The first paired DeepSeek-V4-Flash pilot used 32 update questions and
three from each other category. The ordinary reader received the exact
December 8 evidence and answered afresh. The experimental reader
received up to three complete change messages when at least two qualified
within 2,200 tokens. It reused the ordinary read in nine cases. Both
readers used the same prompts, pinned model and judge. The source selector
had no access to the question category, gold answer, or prior verdict.

| December 9 broad routing | Ordinary read | Change messages |
| --- | ---: | ---: |
| Knowledge updates | 17/32 | 16/32 |
| Other sampled questions | 11/15 | 6/15 |
| All sampled questions | 28/47 | 22/47 |

Seven questions improved and thirteen regressed (exact paired p = 0.263).
All three sampled temporal questions regressed. Five of the seven update
regressions included a short reader reply explicitly declining to give
a definite answer. This motivated testing a narrower plan-question
route with a return to the ordinary evidence when the short read reports
insufficient support. The broad route stays outside the default reader.
The first pilot audited 171 calls and cost at most CNY 1.898058.

The second pilot excluded all 47 questions from the first, the 16
manual witnesses and the reserved 60. It took all 42 remaining questions
matching a current-plan intent, without sampling by verdict or category.
Questions asking for a date, person or quantity bypassed the short read.
An explicit statement of insufficient support sent the reader back to the
ordinary context. Both arms reused the same answer and judge verdict
whenever they returned identical text. The short route had enough
sources for 36 cases and returned to the ordinary context on nine of
those. Neither reference answers nor judge decisions entered routing.

| December 9 plan questions with fallback | Ordinary read | Short read with fallback |
| --- | ---: | ---: |
| Knowledge updates | 21/40 | 19/40 |
| Other plan questions | 1/2 | 0/2 |
| All eligible questions in the second pilot | 22/42 | 19/42 |

Three questions improved and six regressed (exact paired p = 0.508).
This missed the predeclared expansion criterion. Neither short reader
is enabled by default. Under the December 8 baseline, the narrower
intent matched 89 of 655 non-reserved questions and included 43 prior
misses. Even rescuing all 43 would leave substantial work in other
parts of the benchmark.

In a separate offline check, 37 non-reserved abstention questions
had a negative baseline verdict. Of these, 23 contained a concrete
short answer of at most twelve words under the stated opening-phrase
filter. Twelve of those answers appeared verbatim after token
normalization in displayed message bodies, excluding timestamps and
speaker headings. For example, “Risk” appeared in discussion of who
should name a fallback approver, and the question requested the name
of the primary approver. This distinction motivates testing whether
the source establishes the requested relationship. The counts measure
literal occurrence and do not assign a failure cause to all 37 cases.
[Measuring Attribution in Natural Language Generation Models](https://arxiv.org/abs/2112.12870)

The follow-up replay audited 156 calls and cost at most CNY 1.462473.
The two pilots together cost at most CNY 3.360531, bringing the
project upper bound to CNY 410.054240 with CNY 89.945760 remaining
under the CNY 500 cap. Protocols, both readers' answers, costs and
audits are in `bench-results/groupmem-change-briefs-20261209/paired/`
and `bench-results/groupmem-change-escalation-20261209/paired/`.
The full-benchmark scores remain 469/715 for the December 8 replay
and 470/715 for the best prior replay.

### Verify the relationship asserted by a short answer

Seed 121610 drew 96 of 310 eligible short concrete answers uniformly
from the December 8 replay, excluding the reserved cohort and eight
examples used in diagnosis. The reviewer received the original question,
asker, draft, and displayed messages. It could retain the draft, withdraw
a value attached to another fact or explicitly unresolved, or copy a
replacement from a verified message. Changes needed a quotation that
matched its displayed source body after whitespace normalization.
Changed answers went to the same pinned DeepSeek-V4-Flash judge. Identical
answers reused their original verdict. No reference or verdict entered
the reviewer request.

The first reviewer omitted messages whose headers identified the source
via `msg_node=` and messages with a rendered phase footer. After the
source resolver was corrected, all 96 inputs gained evidence. Across
cases, the first run included 4,439 distinct normalized bodies, and
the corrected run included all 5,444. Both the corrected evidence and
review decisions were independently replayed.

| Same questions and drafts | Correct |
| --- | ---: |
| Original reader | 71/96 |
| First review with incomplete evidence | 66/96 |
| Review after restoring all displayed source bodies | 69/96 |

The corrected review retained 91 drafts, withdrew four, and supplied
one replacement. Two previously correct temporal answers regressed and
zero errors were rescued (exact paired p = 0.500). Four sampled cases
were abstention questions and all four remained incorrect. This uniform
short-answer pilot gives limited evidence about abstention alone.
The verified full-context reviewer remains experimental.

### Retrieve originals using the first answer as a second query

The reader's previously generated answer supplies an extra search vector.
The ordinary vector search uses the question. The second search averages
the normalized question and draft embeddings. Interleaving their ranked
source IDs preserves ordinary candidates. An explicitly unsupported draft
uses the ordinary search alone. The second reader sees original messages
with speaker, time and source identifiers. The draft is absent from its
prompt. This adapts document-style query expansion to a stored reader
answer. [HyDE](https://aclanthology.org/2023.acl-long.99/)

Across 655 non-reserved cases, both searches used the same BGE encoder,
source matrix and exclusions at a cutoff of 26. Source ranks were frozen
before matching rare reference phrases. Among 70 eligible previous
misses outside development, interleaving covered 11 references against
seven for the ordinary search. Requiring the phrase to be absent from
both the draft and the ordinary evidence left 53 cases. Coverage was
six against two. These counts are retrieval diagnostics. The benchmark
ranker reproduced all three ordered lists for every case.

Seed 121639 selected 72 questions, twelve per category, excluding the
reserved cohort, prior development questions and the 96-case review.
Each new reader saw the full ordinary prefix and up to 1,800 additional
tokens of original excerpts. On the same sample the archived reader,
the new question-only follow-up and the draft-assisted follow-up each
scored **52/72**. Between the two follow-up arms, three cases improved
and three regressed (paired p = 1.000). The paired pilot replayed
257 requests. The coverage increase did not pass the answer-quality
criterion for expanding the trial.

### Learn a query projection from a team's own records

This offline experiment used the previously verified Healthcare source
descriptions to learn how to retrieve the original message. It used
no benchmark questions for training or calibration. In an initial
hard-negative experiment, exact-source recall at ten on 384 held-out
descriptions dropped from 252 to 84; the transfer run was skipped.
A separate ridge regression fit the difference between description and
source vectors on 2,048 pairs. Two other project channels supplied 384
validation descriptions and selected a blend weight of 0.5. On 384 new
descriptions in two held-out channels, exact-source hits improved from
253 to 277 at ten and from 286 to 310 at 26. The domains and project
split apply to descriptions, and exact-source hits measure the retrieval
task. [Domain adaptation with source-derived training pairs](https://aclanthology.org/2022.naacl-main.168/)

The fixed projection then searched 534 non-reserved *benchmark*
questions in the three other domains. Of 222 with matchable references,
the ordinary top-26 covered 21, the adapted top-26 covered 24 and their
interleave covered 24. Among 56 previous misses outside development,
the corresponding counts were 6, 10 and 7. The predeclared interleave
criterion required four net additional misses covered and achieved one.
No paid answer run or production rollout followed this transfer check.

The initial review cost at most CNY 1.434576, the draft-assisted paired
reader cost CNY 4.544667, and the repaired review cost CNY 1.919748.
The cumulative upper bound is CNY 417.953231, leaving CNY 82.046769
under the 500 budget. Full-benchmark scores remain 469/715 for the
December 8 replay and 470/715 for the best verified historical replay.
The local evidence, case-level answers and cost audits are under
`bench-results/groupmem-claim-review-20261209/`,
`bench-results/groupmem-claim-review-complete-20261209/` and
`bench-results/groupmem-draft-dense-20261209/`. The offline projection
audits are under `bench-results/groupmem-source-adaptation-20261209/`
and `bench-results/groupmem-source-calibrated-20261209/`.

[LongMemEval](https://github.com/xiaowu0162/LongMemEval) covers longer
cross-session recall, conflicting updates, and abstention.
[MemoryAgentBench](https://github.com/HUST-AI-HYZ/MemoryAgentBench) covers
questions about revised facts. Room boundaries, withdrawal propagation,
and receipt verification are exercised by the independent Team tests.
The [CoMemBench leaderboard](https://comembench.world/#leaderboard)
reports verified handoffs and isolation in multi-agent workflows. Its
official scoring also uses withheld evaluation oracles.

### Codex-to-DSH test on two machines

Run the same DFX test with `TEAM_DFX_DSH_SSH_HOST` set to the intended DSH
machine's SSH alias. The local machine runs Codex, Pi, Team, Caddy, and the
scripted model. The SSH machine needs Python 3, DSH, and pnpm on its SSH
command path. `TEAM_DFX_REMOTE_DSH_BIN` can select an installed DSH
executable, and `TEAM_DFX_SSH_CONFIG` can select a test SSH client config.
The host must already be trusted by the SSH client and allow reverse
forwarding on loopback.

```sh
TEAM_DFX_DSH_SSH_HOST=your-test-host \
  python3 -m unittest discover -s tests -p test_dfx_harnesses.py -v
```

Set `CODEX_BIN`, `PI_BIN`, and `CADDY_BIN` locally before running. The test
creates separate workspace credentials and transfers the plugin bundle and
Caddy public certificate to a private temporary directory. It uses SSH
loopback forwards for the HTTPS Team endpoint and scripted model, then
removes its remote profile and closes the forwards. It checks the actual
DSH model-request context before and after withdrawal. Record the two
machines separately when using this test as physical-device evidence.

## Mixed-write replay

Two fixed-seed runs compare the applied patch with full selection on the same
SQLite snapshot for five views. The trajectories include private and team
publishes, restriction, withdrawal, a previously missing required key,
UTF-8 budget boundaries, journal compaction and 132-event bursts.

| Metric | Seed 742 | Seed 3619 |
|---|---:|---:|
| Checks | 1,100 | 1,100 |
| Freshness misses among changed results | 0 / 60 | 0 / 60 |
| Refresh signals among unchanged results | 0 / 1,040 | 0 / 1,040 |
| Unauthorized output among reads with forbidden revisions | 0 / 1,059 | 0 / 1,033 |
| Patch outputs differing from full selection | 0 | 0 |
| Full selections with workspace-watermark invalidation | 1,075 | 1,075 |
| Full selections with dependency-aware refresh | 174 | 169 |

These counts cover the deterministic storage workload. The baseline reruns
selection when the workspace watermark changes. Separate HTTP tests cover
independent credentials and task-scoped views.

## Sparse-write scale check

The same one-context, 30-round workload was run at three sizes on a local
arm64 Mac. Every write adds a lower-ranked candidate and the view already
contains its five allowed items.

| Initial memories | Median refresh | Median full selection |
|---:|---:|---:|
| 1,000 | 0.418 ms | 6.894 ms |
| 10,000 | 0.415 ms | 65.721 ms |
| 50,000 | 0.383 ms | 372.374 ms |

Run `python3 -m examples.benchmark_validation --records 50000 --rounds 30`
to reproduce the largest point. Both paths run in the same process and
transaction per round. These timings measure the cutoff optimization and
full selection in this workload.

## Publication controls

The replay starts both writers from the same workspace state. It compares
actual commits with a policy that rejects stale workspace clocks and a
simulation that checks only written heads and omits the report's declared read
dependency. The two last columns count cases that publish a report based on a
superseded dataset.

| Commit policy | Independent commits accepted | Report first with stale report | Dataset first with stale report |
|---|---:|---:|---:|
| Declared dependencies | 2 / 2 | 0 / 1 | 0 / 1 |
| Entire workspace clock | 1 / 2 | 0 / 1 | 0 / 1 |
| Write-key-only control | 2 / 2 | 1 / 1 | 1 / 1 |

The dependency-aware path rejects the dataset write when the existing report
would become inconsistent. If the dataset commits first, it rejects the report
whose declared input has changed.
