import { beforeEach, describe, expect, it } from "vitest";
import type { WorkerActivity, WorkersBlock } from "./types";
import {
  WORKERS_STALE_MS, ageMs, isStale, receivedAt, resetReceipts, seatView, spoken, tracePhase, workersSummary,
} from "./workers";

const T = Date.parse("2026-12-14T12:00:00.000Z");
const at = (ms: number) => new Date(T + ms).toISOString();

export function seat(over: Partial<WorkerActivity> = {}): WorkerActivity {
  return { pane: 1, label: "claude-opus", agent: "claude", state: "idle", kind: "none", reason: null, line: "",
    since: null, observed_at: at(0), witness: "screen", ...over };
}
export function block(seats: WorkerActivity[], over: Partial<WorkersBlock> = {}): WorkersBlock {
  return { observed_at: at(0), server_now: at(1000), inventory_ok: true, seats, ...over };
}

beforeEach(() => resetReceipts());

describe("seatView: one word per state and kind, shape-coded trace (design-direction.md)", () => {
  it.each([
    [{ state: "working", kind: "turn" }, "Working", "turn", "work", true],
    [{ state: "working", kind: "background", line: "Background command" }, "Working · background", "background", "work", false],
    [{ state: "working", kind: "agents", line: "Sub-agents" }, "Working · sub-agents", "agents", "work", false],
    [{ state: "at_prompt", reason: "permission" }, "At a permission prompt", "prompt", "prompt", false],
    [{ state: "at_prompt", reason: "question" }, "At a question", "prompt", "prompt", false],
    [{ state: "idle" }, "Idle", "idle", "quiet", false],
    [{ state: "unconfirmed", reason: "screen_unreadable" }, "No live reading", "unconfirmed", "quiet", false],
    [{ state: "not_running", reason: "agent_exited" }, "Not running in its pane", "not_running", "quiet", false],
    [{ state: "not_running", reason: "pane_gone" }, "Pane is gone", "not_running", "quiet", false],
    [{ state: "unconfirmed", reason: "unreadable" }, "No live reading", "unconfirmed", "quiet", false],
  ] as const)("%o", (over, word, trace, tone, moving) => {
    const s = seat(over as Partial<WorkerActivity>);
    const v = seatView(s, block([s]), T + 1000, T + 1000);
    expect([v.word, v.trace, v.tone, v.moving]).toEqual([word, trace, tone, moving]);
  });

  it("elapsed is measured against the server clock and spoken in full", () => {
    const s = seat({ state: "working", kind: "turn", since: at(-239_000) });
    const v = seatView(s, block([s]), T + 1000, T + 2000);
    expect(v.meta).toBe("4 min");
    expect(v.phrase).toBe("claude-opus: working, 4 minutes");
  });

  it("background shows its line in the meta and the kind in the word", () => {
    const s = seat({ state: "working", kind: "background", since: at(-40_000), line: "Background command" });
    const v = seatView(s, block([s]), T + 1000, T + 1000);
    expect(v.meta).toBe("41 s · Background command");
    expect(v.phrase).toBe("claude-opus: working, background, 41 seconds");
  });

  it("a dialog over a running background command says both", () => {
    const s = seat({ state: "at_prompt", reason: "permission", line: "At a permission prompt · background command running" });
    expect(seatView(s, block([s]), T, T).phrase).toBe("claude-opus: at a permission prompt, background command running");
  });

  it.each([
    [{ state: "idle" }, "claude-opus: idle"],
    [{ state: "working", kind: "turn" }, "claude-opus: working"],
    [{ state: "at_prompt", reason: "permission" }, "claude-opus: at a permission prompt"],
  ] as const)("cc-worker-idle-since: no since (start not witnessed) shows and speaks no duration: %o", (over, phrase) => {
    const s = seat({ ...(over as Partial<WorkerActivity>), since: null });
    const v = seatView(s, block([s]), T + 1000, T + 1000);
    expect(v.meta).toBe("");
    expect(v.phrase).toBe(phrase);
  });

  it("cc-worker-idle-since: a witnessed idle start shows and speaks its duration", () => {
    const s = seat({ state: "idle", since: at(-119_000) });
    const v = seatView(s, block([s]), T + 1000, T + 1000);
    expect(v.meta).toBe("2 min");
    expect(v.phrase).toBe("claude-opus: idle, 2 minutes");
  });

  it("output is identical across polls that differ only in elapsed", () => {
    const s = seat({ state: "working", kind: "turn", since: at(-10_000) });
    const a = seatView(s, block([s]), T + 1000, T + 1000);
    const b = seatView(s, block([s], { observed_at: at(2000), server_now: at(3000) }), T + 3000, T + 3000);
    expect({ ...a, meta: "", phrase: "" }).toEqual({ ...b, meta: "", phrase: "" });
  });
});

describe("staleness comes from the payload, not only from receipt", () => {
  it("an old observation is stale on arrival", () => {
    const b = block([seat({ state: "working", kind: "turn" })], { observed_at: at(0), server_now: at(WORKERS_STALE_MS + 1) });
    expect(isStale(b, T, T)).toBe(true);
    const v = seatView(b.seats![0]!, b, T, T);
    expect([v.word, v.trace, v.moving, v.tone]).toEqual(["No live reading", "unconfirmed", false, "quiet"]);
    expect(v.meta).toBe("7 s old");
  });

  it("a fresh observation turns stale when no newer block arrives", () => {
    const b = block([seat({ state: "working", kind: "turn" })]);
    expect(isStale(b, T, T + 1000)).toBe(false);
    expect(isStale(b, T, T + 6500)).toBe(false);                       // age = 1 s on arrival + 6.5 s = 7.5 s
    expect(isStale(b, T, T + 6501)).toBe(true);
    expect(seatView(b.seats![0]!, b, T, T + 11_000).meta).toBe("12 s old");
    expect(ageMs(block([], { observed_at: null }), T, T)).toBe(Number.POSITIVE_INFINITY);
  });

  it("receipt is the first time a block is seen, shared by every caller", () => {
    const b = block([]);
    expect(receivedAt(b, T)).toBe(T);
    expect(receivedAt({ ...b }, T + 5000)).toBe(T);
    expect(receivedAt(block([], { server_now: at(3000) }), T + 5000)).toBe(T + 5000);
  });
});

describe("inbox summary", () => {
  const seats = [seat({ state: "working", kind: "turn" }), seat({ label: "claude-sonnet", state: "working", kind: "background" }),
    seat({ label: "codex-a", state: "at_prompt", reason: "permission" }), seat({ label: "codex-b", state: "idle" })];
  it("counts working and at-a-prompt seats", () => {
    expect(workersSummary(block(seats), T, T)).toEqual({ working: 2, prompt: 1, text: "2 working, 1 at a prompt" });
    expect(workersSummary(block([seats[2]!]), T, T)?.text).toBe("1 at a prompt");
  });
  it("is absent with nothing working or at a prompt, with no block, and when stale", () => {
    expect(workersSummary(block([seats[3]!]), T, T)).toBeNull();
    expect(workersSummary(null, T, T)).toBeNull();
    expect(workersSummary(block([]), T, T)).toBeNull();
    expect(workersSummary(block(seats), T, T + 10_000)).toBeNull();
  });
});

describe("helpers", () => {
  it("spells elapsed out for assistive tech", () => {
    expect([spoken("1s"), spoken("40s"), spoken("4m"), spoken("1h 5m"), spoken(null)])
      .toEqual(["1 second", "40 seconds", "4 minutes", "1 hour 5 minutes", null]);
  });
  it("shares one 1.8 s phase", () => {
    expect(tracePhase(1800 * 3 + 250)).toBe("-250ms");
  });
});
