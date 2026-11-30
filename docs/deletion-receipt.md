# Withdrawal receipts

A withdrawal writes the first receipt segment in the same HeavenBase transaction
that hides the target from Team. Withdrawing a source also invalidates memory
versions that depend on it. New authorized Team reads after the recorded
`served_after_seq` exclude those versions. A request already in flight can still
finish, and previously delivered contexts may still have copies.

The same receipt ID follows the existing QuoteMem withdrawal queue. Queue changes
and their receipt segments commit together. Each segment carries the previous
segment's SHA-256 digest. An updated receipt extends the existing chain, so a
previously signed receipt remains an authentic snapshot.

| Stage | What the service observed | Terminal |
| --- | --- | --- |
| `local_retracted` | Team hid the target. | Yes for local-only targets. |
| `upstream_pending` | An operator queued a full-memory QuoteMem forget. | No |
| `upstream_failed` | A transient error delayed the next eligible attempt. The receipt shows its time. | No |
| `upstream_needs_review` | The worker paused after a changed revision, failed authentication, or rejected request. | No |
| `upstream_confirmed` | QuoteMem returned a verified confirmation to Team. | Yes |
| `upstream_unavailable` | The QuoteMem memory or the exact imported quote was unavailable. This also covers retries that see an absent memory after a lost confirmation. | Yes |
| `upstream_skipped` | A Team operator explicitly closed the upstream operation without confirmation. | Yes |

A local-only revision receipt covers that revision. To remove a managed QuoteMem
source upstream, withdraw its imported evidence and explicitly run the existing
`enqueue-quote-withdrawal` command with `--forget-entire-upstream-memory`. The
queue can affect every Team copy of that QuoteMem memory. To close a pending
upstream operation explicitly, run `receipt skip-upstream RECEIPT_ID` against the
Team data directory. Skipping a queued operation closes every receipt linked to
that job. A job with a current worker lease must finish or let the lease expire
first. The public receipt records the skip. Run the worker periodically and it
will honor its persisted retry times. Once an operator fixes a problem, use
`receipt retry-upstream RECEIPT_ID`. If QuoteMem reported a different revision,
this command requires `--expected-revision ID` for the exact revision the
operator just reviewed. The worker checks that exact revision before preparing
the forget operation.

## Export and verify

Generate a signing key once for the service and give reviewers the public key via
a trusted channel.

```sh
quotemem-team receipt keygen --private-key ./receipt-signer.pem --public-key ./receipt-public.pem
export TEAM_RECEIPT_SIGNING_KEY="$PWD/receipt-signer.pem"
quotemem-team --data-dir ./team-authority serve --port 8770
```

The service returns `receipt_id` and `stage` along with the usual response from
`POST /memories/{revision_id}/withdraw` and `POST /evidence/{id}/withdraw`.
The optional `reason_code` accepts `requested`, `incorrect`, `obsolete`,
`privacy`, and `duplicate`. Sending the same operation ID and reason again
returns the same receipt ID with its latest stage.

Authorized callers can send an empty object to `POST /receipts/{receipt_id}/read`,
or send `{"receipt": <saved receipt>}` to `POST /receipts/{receipt_id}/verify`.
The online verifier checks the configured signing key and reports `is_current`
for the saved chain head. In the native DSH plugin, `/team-withdraw <revision-id>`
shows the receipt ID and `/team-receipt <receipt-id>` reads its current stage.
The Shared Memory panel loads the current receipt from the server each time
it opens. It shows the status and offers to copy the ID or download its JSON.
Local operators can export the same public JSON. A verifier can run the second
command with only that file and a trusted public key.

```sh
quotemem-team --data-dir ./team-authority receipt show RECEIPT_ID > withdrawal.json
quotemem-team receipt verify withdrawal.json --public-key ./receipt-public.pem
```

Exit status `0` means the signed chain verifies and the recorded stage is
terminal. Check the stage to learn how it ended. Exit status `2` means the chain
is authentic and pending. Exit status `1` means verification failed. A service
without a configured signing key can still record and read receipt chains. Its
exports lack a signature and cannot pass offline verification. Keep old public
keys to verify artifacts after rotation.

The public receipt contains opaque target IDs, counts, times, and status.
`receipt show RECEIPT_ID --internal` is for local operators who need the recorded
recipient principals, context generations, dependency IDs, request metadata, or
upstream coordinates. Both views omit quotes and assertions.

The signature authenticates the service's statement and detects changes to the
exported JSON through digest and signature checks. It does not independently
inspect the service's database or establish offline freshness. The receipt
reports local exclusion, the observed upstream outcome, and past Team
deliveries. Backup deletion, export recall, and removal from previously
delivered model contexts remain unverified and are marked on the receipt.

## Run a single-user AMLB trial

Use an isolated output directory and install the QuoteMem benchmark extra.
Provide the `benchmarks/sources.json` file from the upstream QuoteMem checkout.
The runner downloads and verifies the pinned public LoCoMo-Refined file if it
is absent. It uses the first conversation by ID unless you specify another one.

```sh
python -m pip install -e . 'quotemem[bench]==0.3.3'
python -m examples.aml_single \
  --sources /path/to/QuoteMem/benchmarks/sources.json \
  --dataset /path/to/locomo_refined.json \
  --output "$(mktemp -d)" --arm team
```

Pass `--dsh-bin` to exercise context removal in the same real DSH session using
an isolated profile and a local prompt observer. Pass `--answer-model` with
`AML_ANSWER_API_KEY` for model answers and upstream local scoring. Pass
`--arm both` to also run QuoteMem's benchmark service and replay. QuoteMem
requires its own benchmark provider environment variables documented upstream.
The withdrawal results and model scores are written separately. Model scores
from one conversation are diagnostic.

If the native replay times out, use a fresh output directory with
`--arm quotemem --native-workspace /path/to/previous-output/quotemem` after
the previous service stops. Use the same dataset, conversation, and QuoteMem
provider configuration. The runner uses the same upstream replay IDs so
committed source requests can be replayed idempotently. Allow more time
with `--native-replay-timeout SECONDS`.

Pass `--semantic` with `TEAM_SEMANTIC_EMBED_KEY` to build the optional room
index and use hybrid recall. The runner writes `team-retrieval.json` with the
number of questions that retrieved any or all annotated sources. Use the same
dataset, conversation, answer model, and top-k for the lexical and hybrid runs.
