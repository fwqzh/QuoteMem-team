# Incident handoff with QuoteMem-team

When payment errors rise during a rollout, the outgoing on-call may
recommend rollback. A database specialist then flags an unverified
migration and the incident commander confirms a different decision.
The next shift needs the active decision, the condition attached to
it, and the discussion that explains it. Incident response already
uses live state records and explicit handoff of responsibility.
[Google SRE on incident management](https://sre.google/sre-book/managing-incidents/).

## What the plugin does

| On-call workflow | Plugin behavior |
| --- | --- |
| Save a finding with its source | Submit a work record and evidence IDs through Room intake. The Room applies sharing rules and returns what was shared, what stayed private and what needs review. |
| Check what the team decided | Ask `memory_state` for the incident Room's current decision. It returns the confirmed revision, author and authorized evidence. Use `memory_context` in native DSH or `context_build` over MCP to search evidence. |
| Update an earlier decision | Propose a replacement against the expected current revision. After confirmation, later reads return the new decision. Earlier authorized versions remain in history. |
| Withdraw a mistaken source | Future reads and context refreshes exclude the invalidated decision. A signed receipt can record withdrawal and prior delivery. Previously delivered copies can remain in old conversations or exports. |

DSH can add authorized Room context to the next model request. Codex and
other MCP clients expose explicit tools. These entry points read the same
Room service. Operators still own approval and production changes.
[Native DSH setup](dsh-room-intake.md) · [Codex and MCP setup](../README.md#mcp-client)
· [Withdrawal receipt details](deletion-receipt.md).

## Try it locally

Run the following from the repository root with Python 3.12 or later.
The fixture uses a new local workspace, synthetic evidence and temporary
credentials. It requires no model API key.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
python -m examples.two_agents --incident-handoff
```

1. The commander confirms rollback. The DBA shares an update that migration
   status is unknown and keeps a separate troubleshooting note private.
2. The commander confirms a replacement. Hold the rollout at 5% until the
   DBA confirms the migration status.
3. The next shift's MCP adapter returns the hold decision and the DBA's
   quote. Rollback remains visible in history. A workspace member outside
   the Room cannot read its decisions.
4. The DBA withdraws the source. The next shift's context drops the
   dependent decision and current state becomes unavailable. The demo
   verifies the signed local receipt against its public key.

The demo exercises the real HTTP service, MCP adapter and HeavenBase
authority locally. The [DFX harness test](dsh-room-intake.md#dfx-acceptance-run)
exercises the host linkage separately with scripted provider responses.
An operational pilot can replay a past incident and measure time to a
correct handoff, stale-decision use, source attribution and requests the
evidence cannot resolve.

## Project evidence and research question

[GroupMemBench](benchmark-coverage.md#groupmembench) measures question
answering over long multi-party histories. The best full run scored
475/715 and a fresh repeat scored 464/715 with DeepSeek-V4-Flash.
Those runs show how much conversation the reader can use. The incident
demo tests whether later reads deliver the same authorized, current
decision after a correction or withdrawal. The benchmark numbers have
their own protocol and do not establish a public rank.

An offline study can compare flat transcript retrieval with versioned
Room state using the same reader, token budget, incident timeline and
access rules. Score the active action, decision author, source, audience,
and explicit uncertainty when a required fact is still missing. Remove
the revision pointer, author or dependency in turn to measure which
parts affect the result. Existing research already separates source
evidence from active state. The proposed study concerns whether a
cross-client handoff still works through changes in state, audience
and the availability of the source.
[EGMemory](https://arxiv.org/html/2609.23465v2).
