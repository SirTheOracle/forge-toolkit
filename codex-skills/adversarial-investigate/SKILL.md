---
name: adversarial-investigate
description: Investigate a Forge fix using isolated native Codex children and produce diagnosis.md.
---

# Adversarial Investigation

Use the qualified native Codex child profile for this worker. Verify that `spawn_agent`, `wait_agent`, and `followup_task` are available. Start independent children with `fork_turns: "none"`. Pass only the specific task, role and format paths, authorized inputs and output paths. Join actual child completions through `wait_agent`, then verify every named artifact on disk. If native children are unqualified or unavailable, report BLOCKED to the orchestrator. A parent-written stand-in or shell-launching a provider cannot establish independence. Keep the existing worker permissions for all children.

## Inputs and evidence

Require `--output-dir`, `--env prod|dev`, and `problem-statement.md` in the output directory before starting. Include `repro.md` when present. Optional `--original-slug` identifies the original build's `final-plan.md`, `implementation.md` and `coder-report.md` under `.dev/proposals/<slug>/`. Give children these artifacts as context. With `--interactive`, pause after each of rounds 1 and 2.

Inspect three to five files at most before delegation. Confirm the evidence floor includes a reproduced or partly reproduced case, original pipeline context, or a concrete telemetry reference. If all three are absent, ask whether to proceed with the low evidence floor. Use observational inputs for prod. If the prod case reproduced in dev, children may test locally using the dev inputs and must explain the environment parity. Restrict live actions to the permissions already granted by this stage and rollout.

## Rounds

1. Spawn investigator A with the forward-from-trigger strategy and investigator B with backward-from-failure-point in the same round. Each gets `agents/investigator.md` and `references/investigation-format.md`. Give A only `investigation-A.md` as output and B only `investigation-B.md`. Each must read the original source and evidence independently. Forbid reading the peer's working files and later rounds' artifacts. Join both and require a top hypothesis, at least two alternatives, evidence for each, a symptom-versus-cause assessment, and at least three concrete source/log references. Send targeted follow-up for a missing or incomplete artifact.
2. Spawn C independently with `agents/inv-synthesizer.md`. Require C to read source and evidence before `investigation-A.md` or `investigation-B.md`. C writes `investigation-C.md`, `review-for-A.md`, and `review-for-B.md`; each isolated review may expose only the recipient's position and the relevant synthesized argument. Verify all three artifacts before review. If A and B independently support the same cause with the same evidence, C may take the convergence path and verify that cause directly against source before writing `diagnosis.md`.
3. Use separate native follow-ups to A and B with `agents/inv-critic.md`. A reads only its own investigation and `review-for-A.md`. B reads only its own investigation and `review-for-B.md`. Join the two critics and record each objection. Keep the review files and child responses separated.
4. Follow up with C using both genuine criticisms and `agents/inv-reconciler.md`. Write `diagnosis.md` using `references/diagnosis-format.md` and `reconciliation-notes.md` containing a verdict and reason for each critique. Verify both files and report their paths. The convergence path needs only the final diagnosis and the two independent investigations.

At each completed round, follow the delivery's handoff instructions if a request file exists. Pass completed artifact paths, open questions and the next round through the handoff format. Resume from those files without replaying completed rounds.

## Deliverable

`diagnosis.md` contains Convergence Status, Environment, Root Cause, Evidence Chain, Hypotheses Considered, Symptom vs Cause Analysis, Confidence and Blocking Items. Use CONVERGED, PARTIALLY CONVERGED, or INSUFFICIENT EVIDENCE as the explicit status. Include Candidate Causes and Required Data when the evidence leaves uncertainty. Preserve the INSUFFICIENT EVIDENCE result when no cause can be supported. Cite concrete evidence, report limitations, and return the requested delivery callback only after verifying the artifacts.
