import { describe, expect, it } from "vitest";
import {
  findAskingMessage, itemLine, itemSince, ownerItems, resolveTarget, shouldFollow, summaryCells, workerNotices,
} from "./session";
import { awaiting, makeAsk, makeDetail, makeMessage, orchestrator, stageFacts } from "./test-fixtures";

const withItems = (items: ReturnType<typeof awaiting>[], summary = {}) =>
  makeDetail("a", { orchestrator: orchestrator({ awaiting_owner: items, ...summary }) });

describe("ownerItems and workerNotices", () => {
  it("splits pane-0 dialogs, asks and questions from worker notices", () => {
    const worker = awaiting("terminal", { pane_label: "pane 2", evidence: "board" });
    const pane0 = awaiting("terminal");
    const question = awaiting("message");
    const d = withItems([question, worker, pane0], { evidence_at: "2026-12-04T10:00:00Z" });
    expect(ownerItems(d)).toEqual([pane0, question]);
    expect(workerNotices(d)).toEqual([worker]);
  });

  it("orders known wait starts oldest first and unknown last, pane 0 always first", () => {
    const older = awaiting("ask", { ask_key: "old" });
    const newer = awaiting("ask", { ask_key: "new" });
    const unknown = awaiting("ask", { ask_key: "missing" });
    const limited = awaiting("terminal", { evidence: "limited" });
    const d = makeDetail("a", {
      asks: [makeAsk("old", { emitted_at: "2026-12-04T09:00:00Z" }), makeAsk("new", { emitted_at: "2026-12-04T11:00:00Z" })],
      orchestrator: orchestrator({ awaiting_owner: [unknown, newer, limited, older] }),
    });
    expect(ownerItems(d)).toEqual([limited, older, newer, unknown]);
    expect(ownerItems(undefined)).toEqual([]);
  });
});

describe("itemSince", () => {
  it("states the wait start and its basis per kind", () => {
    const d = makeDetail("a", {
      asks: [makeAsk("k")],
      orchestrator: orchestrator({ evidence_at: "2026-12-04T10:00:00Z",
        latest_update: { text: "Which table?", occurred_at: "2026-12-04T11:30:00Z", age: "30m ago", text_state: "full",
          predates_open_turn: false, association: "proved", legacy: false } }),
    });
    expect(itemSince(awaiting("ask", { ask_key: "k" }), d)).toEqual({ since: "2026-12-04T11:00:00Z", basis: "since the question was asked" });
    expect(itemSince(awaiting("message"), d)).toEqual({ since: "2026-12-04T11:30:00Z", basis: "since its last reply" });
    expect(itemSince(awaiting("terminal"), d)).toEqual({ since: "2026-12-04T10:00:00Z", basis: "since the dialog opened" });
    expect(itemSince(awaiting("terminal", { evidence: "limited" }), d)).toEqual({ since: null, basis: null });
  });
});

describe("resolveTarget (C13)", () => {
  const d = makeDetail("a", { asks: [makeAsk("k1"), makeAsk("k2", { ask_id: "ask-two" })] });
  it("defaults to a plain message with an ask open and nothing stored", () => {
    expect(resolveTarget(d, undefined)).toEqual({ target: { kind: "message" }, vanished: false });
  });
  it("targets a stored, still actionable ask", () => {
    expect(resolveTarget(d, "k2")).toEqual({ target: { kind: "ask", askKey: "k2", askId: "ask-two", worker: "codex-a" }, vanished: false });
  });
  it("falls back to a message, never another ask, when the stored ask is gone", () => {
    const gone = makeDetail("a", { asks: [makeAsk("k1", { actionable: false }), makeAsk("k2")] });
    expect(resolveTarget(gone, "k1")).toEqual({ target: { kind: "message" }, vanished: true });
    expect(resolveTarget(d, "not-an-ask-key")).toEqual({ target: { kind: "message" }, vanished: true });
  });
});

describe("itemLine and summaryCells", () => {
  it("describes each kind in one line", () => {
    const d = makeDetail("a", { asks: [makeAsk("k", { snippet: "", question_text: "First line\nsecond" })] });
    expect(itemLine(awaiting("ask", { ask_key: "k" }), d)).toBe("First line");
    expect(itemLine(awaiting("message", { question: "  Can we\nship it? " }), d)).toBe("Can we");
    expect(itemLine(awaiting("terminal", { question: "Allow Bash?" }), d)).toBe("Answer in the terminal: Allow Bash?");
  });

  it("falls back for each missing input and never drops the third cell", () => {
    const bare = makeDetail("a", { orchestrator: null, stage: stageFacts({ active_pipeline: null }) });
    expect(summaryCells(bare)).toEqual({
      working: { text: "No pipeline running" },
      latest: { text: "Status unavailable", age: null, note: null },
      waiting: { text: "Nothing right now", more: 0, active: false },
    });
    const slugOnly = makeDetail("a", { stage: stageFacts({ active_pipeline: "alpha" }), orchestrator: orchestrator({ activity: "Idle." }) });
    expect(summaryCells(slugOnly).working.text).toBe("alpha");
    expect(summaryCells(slugOnly).latest.text).toBe("Idle.");
  });

  it("uses the objective excerpt, the latest reply with its note, and the headline plus count", () => {
    const d = makeDetail("a", {
      objective_excerpt: "# Objective\n\nBuild it", objective_source: "Source excerpt",
      orchestrator: orchestrator({ awaiting_owner: [awaiting("message"), awaiting("terminal", { question: "Allow?" })],
        latest_update: { text: "Done **X**", occurred_at: null, age: "1m ago", text_state: "truncated",
          predates_open_turn: true, association: "proved", legacy: false } }),
    });
    const cells = summaryCells(d);
    expect(cells.working).toEqual({ text: "Objective", title: "Source excerpt" });
    expect(cells.latest).toEqual({ text: "Done X", age: "1m ago", note: "Sent before the work now in progress." });
    expect(cells.waiting).toEqual({ text: "Answer in the terminal: Allow?", more: 1, active: true });
  });
});

describe("findAskingMessage", () => {
  const question = awaiting("message", { question: "Fix the key, or scope per tenant?" });
  it("matches the tail of a multi-sentence, multi-line reply", () => {
    const messages = [makeMessage("1", "orchestrator", "Earlier."),
      makeMessage("2", "orchestrator", "QA found duplicates.\n\nFix the key,  or scope\nper tenant?")];
    expect(findAskingMessage(messages, question)).toBe("2");
  });
  it("skips truncated and owner messages and returns null when the redaction differs", () => {
    expect(findAskingMessage([makeMessage("1", "orchestrator", "Fix the key, or scope per tenant?", { text_state: "truncated" })], question)).toBeNull();
    expect(findAskingMessage([makeMessage("1", "owner", "Fix the key, or scope per tenant?")], question)).toBeNull();
    expect(findAskingMessage([makeMessage("1", "orchestrator", "Fix the [REDACTED], or scope per tenant?")], question)).toBeNull();
    expect(findAskingMessage([], question)).toBeNull();
  });
});

describe("shouldFollow", () => {
  it("follows only within 80px of the bottom", () => {
    expect(shouldFollow(1000, 420, 500)).toBe(true);
    expect(shouldFollow(1000, 419, 500)).toBe(false);
  });
});
