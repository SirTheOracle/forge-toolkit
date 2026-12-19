import { describe, expect, it } from "vitest";
import { activitySignals, announcement, elapsed, lastCompleted, needsYou, queuedLine, NO_COMPLETION } from "./activity";
import { itemLine, ownerItems } from "./session";
import { NOW, awaiting, makeAsk, makeDetail, orchestrator, stageFacts } from "./test-fixtures";

describe("elapsed and queuedLine", () => {
  it("formats seconds, minutes and hours, and refuses missing or reversed times", () => {
    expect(elapsed("2026-12-04T11:59:20Z", NOW)).toBe("40s");
    expect(elapsed("2026-12-04T11:57:00Z", NOW)).toBe("3m");
    expect(elapsed("2026-12-04T10:55:00Z", NOW)).toBe("1h 5m");
    expect(elapsed(null, NOW)).toBeNull();
    expect(elapsed("2026-12-04T12:00:01Z", NOW)).toBeNull();
    expect(elapsed("garbage", NOW)).toBeNull();
  });

  it("describes a queued message as waiting to be picked up, with the count when known", () => {
    expect(queuedLine(1)).toBe("1 message is waiting to be picked up");
    expect(queuedLine(2)).toBe("2 messages are waiting to be picked up");
    expect(queuedLine(0)).toBe("A message is waiting to be picked up");
  });
});

describe("lastCompleted", () => {
  it("reads the recorded stage and hides a plain success outcome", () => {
    for (const status of ["done", "DONE", "complete", "passed", null]) {
      expect(lastCompleted(makeDetail("a", { stage: stageFacts({ last_stage_completed: "verify", last_stage_status: status }) })))
        .toEqual({ stage: "verify", outcome: null, text: "verify" });
    }
  });

  it("shows an outcome that qualifies the completion", () => {
    expect(lastCompleted(makeDetail("a", { stage: stageFacts({ last_stage_completed: "qa", last_stage_status: " BLOCKED " }) })))
      .toEqual({ stage: "qa", outcome: "BLOCKED", text: "qa · BLOCKED" });
  });

  it("falls back to a completed progress projection, and never to a running, returned or pending one", () => {
    const progress = (phase: "completed" | "running" | "returned" | "pending") => makeDetail("a", {
      orchestrator: orchestrator({ progress: { phase, text: "t", slug: "alpha", stage: "review", worker: null,
        started_at: null, source_at: null, fresh: true } }) });
    expect(lastCompleted(progress("completed")).text).toBe("review");
    for (const phase of ["running", "returned", "pending"] as const) {
      expect(lastCompleted(progress(phase))).toEqual({ stage: null, outcome: null, text: NO_COMPLETION });
    }
  });

  it("says so when no completion is recorded, even with a latest reply", () => {
    const d = makeDetail("a", { orchestrator: orchestrator({ latest_update: { text: "verify done", occurred_at: NOW, age: "1m ago",
      text_state: "full", predates_open_turn: false, association: "proved", legacy: false } }) });
    expect(lastCompleted(d).text).toBe(NO_COMPLETION);
  });
});

describe("needsYou", () => {
  it("uses the inbox's ownerItems order and itemLine text, with the count of the rest (moved from summaryCells)", () => {
    const d = makeDetail("a", {
      asks: [makeAsk("old", { emitted_at: "2026-12-04T09:00:00Z", snippet: "Old ask" })],
      orchestrator: orchestrator({ state: "waiting_terminal", evidence_at: "2026-12-04T10:00:00Z",
        awaiting_owner: [awaiting("message"), awaiting("ask", { ask_key: "old" }), awaiting("terminal", { question: "Allow?" }),
          awaiting("terminal", { pane_label: "pane 2", evidence: "board" })] }),
    });
    const items = ownerItems(d);
    const needs = needsYou(d);
    expect(needs.text).toBe(itemLine(items[0]!, d));
    expect(needs).toEqual({ kind: "terminal", text: "Answer in the terminal: Allow?", more: 2, lastKnown: false, route: null });
  });

  it("routes a question to the conversation and an ask to the question tray", () => {
    expect(needsYou(makeDetail("a", { orchestrator: orchestrator({ awaiting_owner: [awaiting("message")] }) })))
      .toEqual({ kind: "message", text: "Which table?", more: 0, lastKnown: false, route: "Reply in the conversation below." });
    expect(needsYou(makeDetail("a", { asks: [makeAsk("k")], orchestrator: orchestrator({ awaiting_owner: [awaiting("ask", { ask_key: "k" })] }) })).route)
      .toBe("Answer it in the question tray below.");
  });

  it("points an ask to the question tray only while the tray shows it (actionable)", () => {
    const readOnly = makeDetail("a", { asks: [makeAsk("k", { actionable: false })],
      orchestrator: orchestrator({ awaiting_owner: [awaiting("ask", { ask_key: "k" })] }) });
    expect(needsYou(readOnly)).toEqual({ kind: "ask", text: "Choose a path", more: 0, lastKnown: false, route: null });
    const unknown = makeDetail("a", { asks: [], orchestrator: orchestrator({ awaiting_owner: [awaiting("ask", { ask_key: "k" })] }) });
    expect(needsYou(unknown).route).toBeNull();                 // askFor() finds no ask: the tray does not show it either
  });

  it("No action needed, None in the last view, or Unconfirmed when the queue is empty", () => {
    expect(needsYou(makeDetail("a", { orchestrator: orchestrator({ state: "idle" }) })).text).toBe("No action needed");
    expect(needsYou(makeDetail("a", { orchestrator: orchestrator({ state: "idle" }, { collection: "stale" }) })))
      .toEqual({ kind: "none", text: "None in the last view", more: 0, lastKnown: true, route: null });
    expect(needsYou(makeDetail("a", { orchestrator: orchestrator({ state: "unknown" }) })).text).toBe("Unconfirmed");
    expect(needsYou(makeDetail("a", { orchestrator: orchestrator({ state: "idle", evidence: "none" }) })).text).toBe("Unconfirmed");
    // A1: legacy/limited evidence is also insufficient to characterize an empty owner queue.
    expect(needsYou(makeDetail("a", { orchestrator: orchestrator({ state: "idle", evidence: "legacy" }) })).text).toBe("Unconfirmed");
    expect(needsYou(makeDetail("a", { orchestrator: null })).text).toBe("Unconfirmed");
  });

  it("keeps a retained obligation, marked last known", () => {
    const d = makeDetail("a", { orchestrator: orchestrator({ awaiting_owner: [awaiting("message")] }, { collection: "stale" }) });
    expect(needsYou(d)).toMatchObject({ text: "Which table?", lastKnown: true });
  });

  it("uses the fallback items only when the orchestrator view is absent", () => {
    const fallback = [awaiting("terminal", { question: null, text: "allow Bash(rm)?", evidence: "board" })];
    expect(needsYou(makeDetail("a", { orchestrator: null }), fallback).text).toBe("Answer in the terminal: allow Bash(rm)?");
    expect(needsYou(makeDetail("a", { orchestrator: orchestrator({ state: "idle" }) }), fallback).text).toBe("No action needed");
  });
});

describe("activitySignals and announcement", () => {
  it("never reports a completed stage as the current activity", () => {
    const d = makeDetail("a", { stage: stageFacts({ last_stage_completed: "verify", active_pipeline: "alpha" }),
      orchestrator: orchestrator({ state: "working", live: { ...orchestrator().summary.live, state: "working", line: "Working on your request.",
        kind: "none", observed_by: "none" }, progress: { phase: "completed", text: "verify completed for alpha (context file)", slug: "alpha",
        stage: "verify", worker: null, started_at: null, source_at: null, fresh: false } }) });
    const signals = activitySignals(d);
    expect(signals.activity.map((p) => p.text)).toEqual(["Working on your request."]);
    expect(signals.completed.text).toBe("verify");
  });

  it("dates a retained view's observation against the poll clock, not the snapshot's own generated_at", () => {
    const d = makeDetail("a", { generated_at: "2026-12-04T11:50:00Z", orchestrator: orchestrator({ state: "waiting_work",
      live: { ...orchestrator().summary.live, state: "waiting_work", line: "Waiting on codex-a for coding", kind: "worker_stage",
        observed_by: "hook", observed_at: "2026-12-04T11:49:00Z", since: "2026-12-04T11:49:00Z" } }, { collection: "stale" }) });
    expect(activitySignals(d).observed).toBe("Last observed 1m ago");                 // fallback: the detail's own clock
    const polled = activitySignals(d, [], NOW);                                         // NOW = 12:00, the fleet poll
    expect(polled.observed).toBe("Last observed 11m ago");
    expect(polled.activity.map((p) => p.text)).toEqual(["Waiting on codex-a for coding · 11m"]);
    // A poll clock older than the detail (the detail came from a newer tick) never rolls time back.
    expect(activitySignals(d, [], "2026-12-04T11:40:00Z").observed).toBe("Last observed 1m ago");
    expect(activitySignals(d, [], "not a time").observed).toBe("Last observed 1m ago");
  });

  it("shows an observation age for working or background work, and Last observed for any retained view", () => {
    const observed = (state: "working" | "waiting_work" | "queued" | "idle" | "waiting_owner" | "unknown",
      collection: "ok" | "stale" = "ok") => activitySignals(makeDetail("a", { orchestrator: orchestrator({ state,
        live: { ...orchestrator().summary.live, state, observed_by: "records", observed_at: "2026-12-04T11:56:00Z" } },
        { collection }) })).observed;
    expect(observed("working")).toBe("Observed 4m ago");
    expect(observed("waiting_work")).toBe("Observed 4m ago");
    for (const state of ["queued", "idle", "waiting_owner", "unknown"] as const) expect(observed(state)).toBeNull();
    expect(observed("idle", "stale")).toBe("Last observed 4m ago");
  });

  it("F2b: flags idleDetail only for an idle view whose line carries the accepted-limit text (F-034)", () => {
    const limit = "Idle · last turn complete · a background command is not tracked · implementation returned, not yet picked up.";
    const withLimit = activitySignals(makeDetail("a", { orchestrator: orchestrator({ state: "idle", activity: limit,
      live: { ...orchestrator().summary.live, state: "idle", line: limit, kind: "none", observed_by: "records" } }) }));
    expect(withLimit.idleDetail).toBe(true);
    const plainIdle = activitySignals(makeDetail("a", { orchestrator: orchestrator({ state: "idle" }) }));
    expect(plainIdle.idleDetail).toBe(false);
    const workingState = activitySignals(makeDetail("a", { orchestrator: orchestrator({ state: "working" }) }));
    expect(workingState.idleDetail).toBe(false);
  });

  it("strips a non-last part's trailing period before the join separator (A2), keeping every qualifier", () => {
    const d = makeDetail("a", { orchestrator: orchestrator({ state: "idle",
      live: { ...orchestrator().summary.live, state: "idle", line: "Idle." },
      progress: { phase: "running", text: "running status unconfirmed.", slug: "alpha", stage: "review", worker: null,
        started_at: null, source_at: null, fresh: false } }) });
    // Previously ["running status unconfirmed.", "not recently confirmed"] -> joined by the renderer's
    // " · " as "running status unconfirmed. · not recently confirmed" (the A2 defect).
    expect(activitySignals(d).activity.map((p) => p.text)).toEqual(["running status unconfirmed", "not recently confirmed"]);
  });

  it("V1: workingRow is a hook-verified non-model Working turn, mutually exclusive with thinking", () => {
    const base = orchestrator().summary.live;
    const thinking = activitySignals(makeDetail("a", { orchestrator: orchestrator({ state: "working",
      live: { ...base, state: "working", line: "Thinking or writing", kind: "model", observed_by: "hook" } }) }));
    expect(thinking).toMatchObject({ thinking: true, workingRow: false });
    for (const kind of ["tool", "agent", "worker_stage", "background"] as const) {
      const working = activitySignals(makeDetail("a", { orchestrator: orchestrator({ state: "working",
        live: { ...base, state: "working", line: "Running a command: pytest -q", kind, observed_by: "hook" } }) }));
      expect(working).toMatchObject({ thinking: false, workingRow: true });
    }
    // Generic/unverified evidence (no hook, or a retained view) is never a workingRow, same bar as thinking.
    const unverified = activitySignals(makeDetail("a", { orchestrator: orchestrator({ state: "working",
      live: { ...base, state: "working", line: "Working on your request.", kind: "tool", observed_by: "records" } }) }));
    expect(unverified.workingRow).toBe(false);
    const retained = activitySignals(makeDetail("a", { orchestrator: orchestrator({ state: "working",
      live: { ...base, state: "working", line: "Running a command: pytest -q", kind: "tool", observed_by: "hook" } },
      { collection: "stale" }) }));
    expect(retained.workingRow).toBe(false);
    // Not working at all (idle, waiting on the owner, …): no row either.
    expect(activitySignals(makeDetail("a", { orchestrator: orchestrator({ state: "idle" }) })).workingRow).toBe(false);
  });

  it("announces state and obligation with one closing mark", () => {
    const base = activitySignals(makeDetail("a", { orchestrator: orchestrator({ state: "idle" }) }));
    expect(announcement(base)).toBe("Orchestrator Idle. Needs you: No action needed.");
    expect(announcement({ ...base, needs: { ...base.needs, text: "Which table?", more: 0 } })).toBe("Orchestrator Idle. Needs you: Which table?");
    expect(announcement({ ...base, needs: { ...base.needs, text: "Which table?", more: 2 } }))
      .toBe("Orchestrator Idle. Needs you: Which table? and 2 more.");
  });
});
