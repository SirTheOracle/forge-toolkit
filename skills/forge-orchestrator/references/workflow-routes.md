# Build and Fix Routes

## Selection Before Assignment

Dispatch staged work with `forge-bridge dispatch --worker auto`. The decision filters
tier, skill, lane and structural exclusions before applying workload and availability.
Read `SELECTED` and `DISPATCHED` for the actual worker and stage, including a collapsed
author route. Use those for wait and digest. `forge route --decide` previews this
decision. `wait`, `refused` and `local-prerequisites` are non-dispatch outcomes.

Ad-hoc work (`--stage adhoc`) has no template, tier, or default worker: route it
with the `--worker` the user named, then dispatch with `--source-prompt FILE`.
A route without `--worker`, or a dispatch without `--source-prompt`, is refused.
In the prompt file, write the callback command with the literal absolute path of
the packaged `forge-bridge` you are running. Never `$PWD`, `~` or another
variable: a Claude worker stops at a permission prompt when the command name is
not a literal, and only the packaged tools directory is pre-approved.

Use `--worker` for an explicit user request. Never replace an ineligible explicit
request. Use `--assigned-worker` after assignment: an unavailable assigned worker
halts/waits. Do not mark a worker unavailable merely because its lane is
ineligible. Capability restrictions alone do not open the local-QA exception.

<!-- forge-route-table:begin -->
Eligibility under the default `contain` rollout, before roster and workload checks.

| Stage | Tier | Eligible workers | Restrictions and conditions |
| --- | --- | --- | --- |
| `proposal` | Local | Pane 0 | Native isolated proposal workflow required |
| `coding` | THROUGHPUT | `claude-sonnet` | `codex-b` (reviewed-host-required) |
| `coding-author` | THROUGHPUT | `claude-sonnet`, `codex-b` | — |
| `fix-code` | HIGH | `claude-opus` | `codex-a` (reviewed-host-required) |
| `fix-code-author` | HIGH | `claude-opus`, `codex-a` | Quick fix pins eligible Codex A; full fix uses ranking |
| `fix-investigate` | HIGH | `claude-opus` | `codex-a` (worker-skill-unsupported). Claude Agent Teams skill; Codex native-child port requires qualification |
| `fix-investigate-solo` | HIGH | `claude-opus`, `codex-a` | — |
| `fix-plan` | HIGH | `claude-opus` | `codex-a` (worker-skill-unsupported). Claude Agent Teams skill; Codex native-child port requires qualification |
| `fix-plan-review` | HIGH | `claude-opus`, `codex-a` | Auto excludes the planner when a peer is eligible |
| `fix-plan-revise` | HIGH | `claude-opus` | `codex-a` (worker-skill-unsupported). Claude Agent Teams skill; Codex native-child port requires qualification |
| `fix-plan-solo` | HIGH | `claude-opus`, `codex-a` | — |
| `fix-qa` | HIGH | `claude-opus` | `codex-a` (worker-skill-unsupported). Auto prefers a worker outside the tested tree’s contributor set |
| `fix-qa-retry` | HIGH | `claude-opus` | `codex-a` (worker-skill-unsupported). Auto prefers a worker outside the tested tree’s contributor set |
| `fix-reproduce` | HIGH | `claude-opus` | `codex-a` (worker-skill-unsupported). Runs live reproduction and production observation |
| `fix-scout` | HIGH | `claude-opus`, `codex-a` | — |
| `impl-review` | HIGH | `claude-opus`, `codex-a` | Auto excludes the implementation worker when a peer is eligible |
| `implementation` | HIGH | `claude-opus`, `codex-a` | — |
| `incorporate` | HIGH | `claude-opus`, `codex-a` | — |
| `proposal-lite` | HIGH | `claude-opus`, `codex-a` | — |
| `qa` | THROUGHPUT | `claude-sonnet` | `codex-b` (reviewed-host-required). Auto prefers a worker outside the tested tree’s contributor set |
| `qa-fix` | THROUGHPUT | `claude-sonnet` | `codex-b` (reviewed-host-required) |
| `qa-fix-author` | THROUGHPUT | `claude-sonnet`, `codex-b` | — |
| `qa-retry` | THROUGHPUT | `claude-sonnet` | `codex-b` (reviewed-host-required). Auto prefers a worker outside the tested tree’s contributor set |
| `review` | HIGH | `claude-opus`, `codex-a` | Auto prefers the opposite proposal provider; named routes use provider order |
| `verify` | HIGH | `claude-opus` | `codex-a` (reviewed-host-required). Always refuses the latest QA worker |
<!-- forge-route-table:end -->

## Local Exceptions

For proposal, require native isolated A/B generation, independent critique and
follow-up, fresh C synthesis, disk contracts, local pending log/close, and a
path-only digest child. Missing primitives halt; neither a single-context
substitute nor a shell-launched model is an equivalent implementation.

For local build QA/QA-retry, require all of: Codex B observed unavailable, no
eligible throughput worker available, native isolated live-QA children under
the selected host policy, and the exact session/slug/stage infra lock held.
`local-prerequisites` merely lists these checks; it does not certify them.
Use the provider adapter. Render before logging, hold the lock through all
children and asks, close the local pending on every terminal exit, confirm no
unsafe process remains, release, then digest. Never send a worker callback for
local work. Never generalize this exception to fix stages.

## Workflow Decisions

Keep the canonical sequence and conditional branches unchanged for both hosts:

- Build: proposal, review, conditional incorporation, implementation, impl-review,
  coding-author and coding, QA, conditional qa-fix-author and qa-fix then qa-retry, verify, bridge verify-decision
  and finalize. Stop for the operator's PR instructions; never open a PR.
- Fix: both `forge-fix-pipeline SLUG` and `/forge fix-pipeline SLUG`
  use the same packet and HIGH routes. Optional reproduce precedes investigation;
  re-tier and budget checks precede planning; review may authorize one revision.
  fix-code-author and its fix-code integration precede QA. Stop for operator verification and PR.
- INSUFFICIENT EVIDENCE, SPEC FIDELITY REJECT, TIER-REDUCED, exhausted budget,
  missing artifacts, or STILL REPRODUCES halt. Never upgrade these to HIGH/0.
- Allow only the canonical one automatic investigate/plan alternation and one
  plan-review/revise cycle. Further cycles need an operator decision.
- A fix-QA correction requires operator authorization and HIGH fix-code before
  fix-qa-retry, never the throughput build qa-fix route or a local correction.
- Retry QA reads the bridge snapshot (`prior-issues.md` or `prior-fix-issues.md`)
  before replacing its canonical report. Every omitted prior major/critical
  remains open. Digest-only retries read the same snapshot without dispatch,
  reset, pending creation, or worker rerun.

## Recovery

Use delivery/session/incarnation/root identity, never artifact mtime or a generic
Stop event, for terminality. Queued, stale, foreign, or superseded callbacks do
not authorize advancement. Keep locks during asks, BLOCKED, waits, pause, stalled
turns, or dead-worker repair. Use owned continuation/supersede/park operations;
unknown legacy rows remain unadopted and require explicit proven log-response
recovery. Do not force-reap a delivery to manufacture acceptance.

After a failed digest, preserve terminal callback identity and retry the digest
from disk. On resume, reload the canonical protocol, adapter, context and actual
artifacts before choosing the next stage. Completed work is not redispatched.
Missing/contradictory commit evidence, including an unevidenced no-change claim,
blocks rather than causing a fake commit or an ERROR-to-DONE conversion.

Local regression results establish these contracts, not native model behavior.
Unmeasured child capabilities and external defect gates remain explicit P6
qualification limits; do not silently enable a provider profile from fixtures.
