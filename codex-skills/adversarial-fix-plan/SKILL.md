---
name: adversarial-fix-plan
description: Plan or revise a diagnosed Forge fix with isolated native Codex children and produce fix-plan.md.
---

# Adversarial Fix Planning

Use the qualified native Codex child profile for this worker. Require `spawn_agent`, `wait_agent` and `followup_task`. Spawn each independent child with `fork_turns: "none"` and only its explicit task, role, format, input and output paths. Join genuine child completions and verify their files on disk. Report BLOCKED if this profile is unavailable. Keep the worker's existing permissions. A parent-written stand-in or shell-launched provider cannot establish child independence.

## Inputs and diagnosis gate

Require `--output-dir`, `--env prod|dev`, `diagnosis.md` and `problem-statement.md` before planning. Include `repro.md` when present. Optional `--original-slug` identifies the original build's `final-plan.md`, `implementation.md` and `coder-report.md` under `.dev/proposals/<slug>/` as context. Consider production blast radius, staged release and exact rollback steps for prod.

Read the value below `## Convergence Status` in `diagnosis.md`. Proceed for CONVERGED. For PARTIALLY CONVERGED, have the Robust planner consider the other plausible causes while designing defenses. For INSUFFICIENT EVIDENCE or an unparseable status, write `fix-plan.md` with a BLOCKED Status, the cause of the block, Required Action pointing to the diagnosis's Required Data, `CONFIDENCE: N/A`, and `BLOCKING_ITEMS: 1`. A later material block likewise requires a blocked `fix-plan.md` with its specific reason. Do not advance to coding from a blocked plan.

## Full planning

Run full planning when `fix-review.md` is absent. Orient from at most three to five files before delegation.

1. Spawn isolated planner A (Surgical) and planner B (Robust) in the same round. Give each `agents/fix-planner.md`, `references/fix-plan-format.md`, and the scoped inputs. A writes `fixA.md`, B writes `fixB.md`; each reads the original source independently and sees only its own working files. Join both. Require diagnosis reference, fix approach, file-level changes, sequencing where needed, defenses with rationale, tests, rollback, and risk assessment. Request a specific follow-up for missing artifacts. If either planner finds a material problem with the diagnosis, record it in a blocked plan and return it to the orchestrator.
2. Spawn C with `agents/fixp-synthesizer.md`. C reads source and diagnosis before reading `fixA.md` or `fixB.md`, verifies both against actual code, then writes `fixC.md`, `review-for-A.md`, and `review-for-B.md`. Each review is isolated. Verify all three before feedback. If independent planners agreed on files and fix, C may take the convergence path, checking the aligned proposal independently and producing the final plan directly.
3. Follow up separately with A and B using `agents/fixp-critic.md`. A reads only `fixA.md` and `review-for-A.md`; B reads only `fixB.md` and `review-for-B.md`. Join both and preserve each genuine objection.
4. Follow up with C using `agents/fixp-reconciler.md` and both critiques. C writes `fix-plan.md` using `references/fix-plan-final-format.md` and `reconciliation-notes.md`. Record a verdict and justification for every critique. The convergence path needs only `fixA.md`, `fixB.md` and `fix-plan.md`.

If `--interactive` is supplied, pause after rounds 1 and 2 for review. At each completed round, follow the delivery's handoff instructions when requested. Use the completed files and next unit to resume.

## Revision

A present `fix-review.md` selects revision mode. Require an existing `fix-plan.md` and a fresh structured review of more than 200 bytes. If the review appears stale or lacks structure, surface the reason and ask whether it should be reissued or consumed under the existing workflow. Use one fresh isolated reviser with `agents/fixp-reviser.md` and the old plan, diagnosis, and review. Write the new `fix-plan.md` and `revision-notes.md`, classifying every substantive point as accepted, partly accepted, or rejected with rationale. Verify the revised plan and audit. Retry a concrete artifact gap once. Archive the consumed review as `fix-review-<timestamp>.md` only after the revision passes its gate.

## Deliverable

Use the final format verbatim for the downstream section and status names. Verify Status, Diagnosis Reference, Environment, Fix Approach, Changes, Sequencing, Defenses, Test Plan, Rollback Plan, Risk Assessment, Confidence and Blocking Items. Confirm test plans cover the diagnosed cause and the affected adjacent behavior, and edits follow the original constraints. Report confidence, blocking items and artifact paths through the assigned delivery callback.
