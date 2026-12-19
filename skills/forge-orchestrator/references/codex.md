# Codex Host Adapter

Use native file-read tools to load the explicit protected canonical protocol
and this adapter on fresh entry, reinvocation, compaction, resume and restart.
Never depend on automatic discovery precedence or a remembered marker.
Reinvocation means the entry is issued again. A new operator request in the same
live conversation is not one: do not re-read the protocol or this adapter for it.

## Shell Commands Outlive The Yield

`exec_command` returns when `yield_time_ms` elapses even if the command is
still running. That result has no exit code and carries a session/cell id.
It is NOT a failure: the command is still executing and may already have
delivered its effect. A `forge-bridge send` routinely takes 10-15 s (admission,
hygiene, delivery) and `wait` runs until the callback or its own timeout.

- Run every `forge`/`forge-bridge` command with `yield_time_ms` of at least
  120000, and `wait` with at least its `--timeout` plus 30000.
- A result without an exit code means "still running": keep polling that same
  session/cell until it exits. Judge success only from the final exit code and
  output.
- Never re-issue a `send`, `dispatch` or `callback` because a result was empty
  or had no exit code, and never escalate to `--force` for that reason. Check
  `forge-bridge read <worker> 40` or `wait` instead. The bridge refuses an
  identical re-send with `DUPLICATE_SEND`; treat that as proof the first
  delivery landed, not as an error to work around.
- Measure round-trip time from the first successful send, not from a retry.

## Children

Use the native collaboration API proved by P1: `spawn_agent`,
`send_message`, `followup_task`, and `wait_agent`. Tool availability is a
precondition. If unavailable, block; do not substitute shell providers or
sequential parent execution.

For a digest, call `spawn_agent` with a unique task name, `fork_turns: "none"`,
and `message: "Follow <DIGEST_PROMPT>"`. Pass only the rendered file path.
Wait for completion with `wait_agent`; consume the child's final report.
Never fork parent history or inject producer artifact text into that message.
Missing completion, failed child, absent confidence/blocking verdict or a
DIGEST_PROMPT_ERROR blocks advancement. Retry rendering/the child only.

For local proposal, load the protected Codex adversarial-proposal skill.
Create A and B independently with `fork_turns: "none"`, disjoint task prompts,
and the same rendered constraints/frame challenge. Keep their proposals
isolated. After both complete, create fresh C with `fork_turns: "none"` and
only the designated synthesis inputs. Send separate feedback with
`followup_task` (which resumes an idle child) or `send_message` to a running
child; join native completions with `wait_agent`. Follow the skill's rounds,
artifacts and review boundaries without translating them to Claude tool calls.

Use the qualified host/child model configuration. Native Codex children are
not worker panes; do not dispatch to their names through forge-bridge. P1
observed isolated child identities and behavior but opaque message plaintext:
do not claim plaintext-attested isolation. Approval cannot be delegated to
project instructions, mutable generic Forge hooks, or unrestricted shell rules.

## Staged Work

Dispatch with `--worker auto` using the protected bridge. Follow the canonical
author/integrator flow for build and fix work, including separate author and
integrator waits and native digest children. On a qualifying handoff execute or
resume the bridge transition and wait for the recorded successor. Keep the infra
lock through the handoff and leave reset to the bridge.

## Gated Local QA

First apply all local-QA prerequisites in `workflow-routes.md`. Confirm native
live-QA tool access under the actual child policy; spawn_agent availability and
ordinary worker QA success do not establish that capability. Missing access
blocks fallback. Never substitute sequential parent QA or a shell model runner.

Only under the canonical local build QA fallback, hold the infra lock and run
`local-render --stage qa` (or qa-retry) with this host provider before logging
pending work. Load the protected Codex adversarial-qa skill and implement its
isolated A/B/C rounds using the same non-forked native operations above. Carry
the rendered constraints and exact `.dev/qa/{slug}` output paths into child
inputs. Join all children, close the existing local pending with log-response,
release the infra lock, and run the digest. Do not emit a worker callback.
