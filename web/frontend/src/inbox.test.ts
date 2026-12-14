import { describe, expect, it } from "vitest";
import {
  buildInbox, classify, defaultSelection, itemCovered, needCount, nextNeedsYou, pairDetail, rowCovered,
} from "./inbox";
import type { CoverIntent, InboxRow } from "./inbox";
import type { OrchestratorActivity, SessionDetailView } from "./types";
import { awaiting, makeAsk, makeCard, makeDetail, makeFleet, makeReceipt, NOW, orchestrator, stageFacts } from "./test-fixtures";

const detailWith = (key: string, items: ReturnType<typeof awaiting>[], revision = 1, summary = {}) =>
  makeDetail(key, { revision, orchestrator: orchestrator({ awaiting_owner: items, ...summary }) });

describe("classify: the §3.2 decision table, first match wins", () => {
  it.each([
    ["1 waiting_terminal", makeCard("a", { status: "waiting_terminal" }), undefined, "needs", "Terminal"],
    ["2 pane-0 dialog, known state", makeCard("a", { awaiting_count: 1 }), detailWith("a", [awaiting("terminal")]), "needs", "Terminal"],
    ["3 C12 unknown + exact pane-0 record", makeCard("a", { status: "unknown", awaiting_count: 1 }), detailWith("a", [awaiting("terminal")]), "needs", "Terminal"],
    ["3 C12 unknown + limited pane-0 record", makeCard("a", { status: "unknown", awaiting_count: 1 }), detailWith("a", [awaiting("terminal", { evidence: "limited" })]), "needs", "Terminal"],
    ["4 waiting_owner", makeCard("a", { status: "waiting_owner" }), undefined, "needs", "Question"],
    ["5 open ask on the card", makeCard("a", { open_ask_count: 1 }), undefined, "needs", "Question"],
    ["6 conversational question while working", makeCard("a", { awaiting_count: 1 }), detailWith("a", [awaiting("message")]), "needs", "Question"],
    ["7 only a worker notice (R1)", makeCard("a", { awaiting_count: 1 }), detailWith("a", [awaiting("terminal", { pane_label: "pane 2", evidence: "board" })]), "running", null],
    ["8 C5 unknown, nothing awaited", makeCard("a", { status: "unknown" }), undefined, "running", null],
    ["8 idle", makeCard("a", { status: "idle" }), detailWith("a", []), "running", null],
    ["8 queued", makeCard("a", { status: "queued" }), undefined, "running", null],
    ["8 alerts only (C3: blocked worker / finished verify)", makeCard("a", { status: "idle", board_items: [{ condition: "WORKER-STALLED", row_class: "hot", state: null, msg: "m", slug: null, stage: null, acked: false, session: "a", root: "/p", label: null }] }), undefined, "running", null],
  ])("%s", (_name, card, detail, group, reason) => {
    expect(classify(card, detail as SessionDetailView | undefined)).toEqual({ group, reason });
  });

  it("never groups on a detail ask item; row 5 reads the card", () => {
    const d = detailWith("a", [awaiting("ask", { ask_key: "k" })]);
    expect(classify(makeCard("a", { awaiting_count: 1, open_ask_count: 0 }), d)).toEqual({ group: "running", reason: null });
  });

  it("guard: a zero awaiting_count never consults the detail", () => {
    expect(classify(makeCard("a", { awaiting_count: 0 }), detailWith("a", [awaiting("message")]))).toEqual({ group: "running", reason: null });
    expect(classify(makeCard("a", { status: "unknown", awaiting_count: 0 }), detailWith("a", [awaiting("terminal")]))).toEqual({ group: "running", reason: null });
  });
});

describe("pairDetail and the mixed-obligation race", () => {
  const card = makeCard("a", { awaiting_count: 1 });
  it("pairs an equal or newer detail and refuses an older one", () => {
    const d5 = detailWith("a", [], 5);
    expect(pairDetail(card, 5, d5)).toBe(d5);
    expect(pairDetail(card, 4, d5)).toBe(d5);
    expect(pairDetail(card, 6, d5)).toBeUndefined();
    expect(pairDetail(card, 6, undefined)).toBeUndefined();
  });

  it("a revision-6 card with only a worker notice left is Running even though the revision-5 detail lists a question or dialog", () => {
    const fleet = makeFleet([makeCard("a", { awaiting_count: 1, status: "working", open_ask_count: 0 })], { revision: 6 });
    expect(buildInbox(fleet, { a: detailWith("a", [awaiting("message")], 5) })[0]!.group).toBe("running");
    expect(buildInbox(fleet, { a: detailWith("a", [awaiting("terminal")], 5) })[0]!.group).toBe("running");
  });
});

describe("buildInbox rows and order", () => {
  it("orders Needs you by known wait, unknown last, ties by key, and Running by key, stably across polls", () => {
    const fleet = makeFleet([
      makeCard("d", { status: "idle" }),
      makeCard("c", { open_ask_count: 1, awaiting_count: 1 }),
      makeCard("b", { status: "waiting_owner" }),
      makeCard("a", { open_ask_count: 1, awaiting_count: 1 }),
      makeCard("z", { status: "waiting_owner" }),
      makeCard("e"),
    ]);
    const details = {
      a: makeDetail("a", { asks: [makeAsk("ka", { emitted_at: "2026-12-04T11:00:00Z" })], orchestrator: orchestrator({ awaiting_owner: [awaiting("ask", { ask_key: "ka" })] }) }),
      c: makeDetail("c", { asks: [makeAsk("kc", { emitted_at: "2026-12-04T10:00:00Z" })], orchestrator: orchestrator({ awaiting_owner: [awaiting("ask", { ask_key: "kc" })] }) }),
    };
    const first = buildInbox(fleet, details).map((row) => row.key);
    expect(first).toEqual(["c", "a", "b", "z", "d", "e"]);
    expect(buildInbox(fleet, details).map((row) => row.key)).toEqual(first);
  });

  it("builds the Needs-you anatomy from the headline item", () => {
    const fleet = makeFleet([makeCard("a", { open_ask_count: 1, awaiting_count: 3, board_items: [
      { condition: "NEEDS-ASK", row_class: "hot", state: null, msg: "asked", slug: null, stage: null, acked: false, session: "a", root: "/p", label: null },
      { condition: "OLD", row_class: "hot", state: null, msg: "acked", slug: null, stage: null, acked: true, session: "a", root: "/p", label: null }] })]);
    const d = makeDetail("a", { asks: [makeAsk("k", { snippet: "Choose a **path**", slug: "alpha", stage: "coding" })],
      orchestrator: orchestrator({ awaiting_owner: [awaiting("ask", { ask_key: "k" }), awaiting("message"), awaiting("terminal", { pane_label: "pane 2" })] }) });
    const row = buildInbox(fleet, { a: d })[0]!;
    expect(row).toMatchObject({ group: "needs", reason: "Question", main: "Choose a path", context: "alpha · coding",
      wait: "1h", waitBasis: "since the question was asked", more: 1, covered: false });
    expect(row.alerts.map((alert) => alert.condition)).toEqual(["NEEDS-ASK"]);
  });

  it("falls back to the card when no detail is paired, and to the pipeline for context", () => {
    const fleet = makeFleet([makeCard("a", { status: "waiting_terminal", status_text: "Waiting in the terminal.",
      stage: stageFacts({ active_pipeline: "alpha", session_pending_stage: "qa" }) })], { revision: 3 });
    const row = buildInbox(fleet, { a: detailWith("a", [awaiting("terminal")], 2) })[0]!;
    expect(row).toMatchObject({ reason: "Terminal", main: "Waiting in the terminal.", context: "alpha · qa", wait: null });
    const bare = buildInbox(makeFleet([makeCard("b", { status: "waiting_owner", status_text: "" })]), {})[0]!;
    expect(bare.context).toBe("No pipeline running");
  });

  it("a limited pane-0 dialog has no wait time and sorts last", () => {
    const fleet = makeFleet([makeCard("a", { status: "unknown", awaiting_count: 1 }), makeCard("b", { status: "waiting_terminal", awaiting_count: 1 })]);
    const rows = buildInbox(fleet, {
      a: detailWith("a", [awaiting("terminal", { evidence: "limited", question: "Trust this folder?" })]),
      b: detailWith("b", [awaiting("terminal")], 1, { evidence_at: "2026-12-04T11:55:00Z" }),
    });
    expect(rows.map((row) => [row.key, row.reason, row.wait])).toEqual([["b", "Terminal", "5m"], ["a", "Terminal", null]]);
    expect(rows[1]!.main).toBe("Answer in the terminal: Trust this folder?");
  });

  it("builds Running rows: worker notice first, then status text when unconfirmed, then the latest reply", () => {
    const fleet = makeFleet([
      makeCard("a", { awaiting_count: 1, stage: stageFacts({ session_pending_stage: "coding" }) }),
      makeCard("b", { status: "unknown", status_text: "No evidence for 12m." }),
      makeCard("c", { status: "idle", status_text: "Idle." }),
      makeCard("d", { status: "idle", status_text: "" }),
    ]);
    const rows = buildInbox(fleet, {
      a: detailWith("a", [awaiting("terminal", { pane_label: "pane 2", evidence: "board" })]),
      b: makeDetail("b", { orchestrator: orchestrator({ latest_update: { text: "An older reply", occurred_at: null,
        age: null, text_state: "full", predates_open_turn: false, association: "proved", legacy: false } }) }),
      c: makeDetail("c", { orchestrator: orchestrator({ latest_update: { text: "Export handler done\nmore", occurred_at: null,
        age: null, text_state: "full", predates_open_turn: false, association: "proved", legacy: false } }) }),
    });
    expect(rows.map((row) => [row.key, row.main, row.context, row.warning])).toEqual([
      ["a", "A worker (pane 2) is waiting for terminal permission.", "coding · working", true],
      ["b", "No evidence for 12m.", "unconfirmed", false],
      ["c", "Export handler done", "idle", false],
      ["d", "No activity recorded yet", "idle", false],
    ]);
  });
});

describe("live activity (F-001: a working/waiting row shows its OWN current activity)", () => {
  const live: OrchestratorActivity = { state: "working", line: "Running a command: pytest", since: NOW, kind: "tool",
    in_flight_count: 2, observed_at: NOW, observed_by: "hook", unknown_reason: null, text_as_of: NOW,
    conversation: "as_of", conversation_note: "Turn in progress" };
  const latest = { text: "Export handler done\nmore", occurred_at: null, age: null, text_state: "full" as const,
    predates_open_turn: true, association: "proved" as const, legacy: false };

  it("shows the current activity, not an earlier finished reply, for a working session", () => {
    const plain = buildInbox(makeFleet([makeCard("a", { status: "working", status_text: "Working on your request." })]),
      { a: makeDetail("a", { orchestrator: orchestrator({ latest_update: latest }) }) });
    const withLive = buildInbox(makeFleet([makeCard("a", { status: "working", status_text: live.line, activity: live })]),
      { a: makeDetail("a", { orchestrator: orchestrator({ state: "working", activity: live.line, live, latest_update: latest },
        { transcript_messages: 9 }) }) });
    expect(plain[0]!.main).toBe("Working on your request.");
    expect(withLive[0]!.main).toBe(live.line);
    expect(`${withLive[0]!.context} ${withLive[0]!.main}`).toMatch(/working|Running a command: pytest/i);
    expect(withLive[0]!.group).toBe("running");
  });

  it("waiting_work is Running; an ask or an owed reply alongside background work is Needs you", () => {
    const waiting: OrchestratorActivity = { ...live, state: "waiting_work", line: "1 background agent running", kind: "agent" };
    expect(classify(makeCard("a", { status: "waiting_work", activity: waiting }), undefined))
      .toEqual({ group: "running", reason: null });
    expect(classify(makeCard("a", { status: "waiting_work", activity: waiting, open_ask_count: 1 }), undefined))
      .toEqual({ group: "needs", reason: "Question" });
    expect(classify(makeCard("a", { status: "waiting_owner", activity: { ...waiting, state: "waiting_owner" } }), undefined))
      .toEqual({ group: "needs", reason: "Question" });
    const owed = makeCard("a", { status: "working", activity: live, awaiting_count: 1 });
    expect(classify(owed, detailWith("a", [awaiting("message")]))).toEqual({ group: "needs", reason: "Question" });
    expect(classify(makeCard("a", { status: "waiting_terminal", activity: { ...live, state: "waiting_terminal" } }), undefined))
      .toEqual({ group: "needs", reason: "Terminal" });
  });
});

describe("coverage (§3.6)", () => {
  const question = awaiting("message");
  const ask = awaiting("ask", { ask_key: "k" });
  const asked = (since: string | null, queued = 0) => makeDetail("a", { orchestrator: orchestrator({ queued_count: queued,
    awaiting_owner: [question], latest_update: since === null ? null : { text: "Which table?", occurred_at: since, age: null,
      text_state: "full", predates_open_turn: false, association: "proved", legacy: false } }) });
  const message = (receipt?: ReturnType<typeof makeReceipt>): CoverIntent => ({ action: "message", body: { text: "x" }, receipt });

  it("covers a question while the message is pending", () => {
    expect(itemCovered(question, message(), asked("2026-12-04T11:40:00Z"), NOW)).toBe(true);
    expect(itemCovered(question, message(makeReceipt({ state: "running" })), asked("2026-12-04T11:40:00Z"), NOW)).toBe(true);
  });
  it("covers a delivered message sent after the question, but not a new question asked after the send", () => {
    expect(itemCovered(question, message(makeReceipt({ created_at: "2026-12-04T11:50:00Z" })), asked("2026-12-04T11:40:00Z"), NOW)).toBe(true);
    expect(itemCovered(question, message(makeReceipt({ created_at: "2026-12-04T11:50:00Z" })), asked("2026-12-04T11:55:00Z"), NOW)).toBe(false);
  });
  it("covers a queued reply even when the question looks newer (F7)", () => {
    expect(itemCovered(question, message(makeReceipt({ created_at: "2026-12-04T11:50:00Z" })), asked("2026-12-04T11:55:00Z", 1), NOW)).toBe(true);
  });
  it("without a since, covers for 60 s after the receipt finished", () => {
    expect(itemCovered(question, message(makeReceipt({ finished_at: "2026-12-04T11:59:30Z" })), asked(null), NOW)).toBe(true);
    expect(itemCovered(question, message(makeReceipt({ finished_at: "2026-12-04T11:58:00Z" })), asked(null), NOW)).toBe(false);
  });
  it("covers an ask only with an answer to that ask key", () => {
    const d = makeDetail("a", { asks: [makeAsk("k")] });
    expect(itemCovered(ask, { action: "answer", body: { ask_key: "k" } }, d, NOW)).toBe(true);
    expect(itemCovered(ask, { action: "answer", body: { ask_key: "k" }, receipt: makeReceipt({ action: "answer" }) }, d, NOW)).toBe(true);
    expect(itemCovered(awaiting("ask", { ask_key: "other" }), { action: "answer", body: { ask_key: "k" } }, d, NOW)).toBe(false);
    expect(itemCovered(ask, message(), d, NOW)).toBe(false);
  });
  it("never covers a terminal dialog, an uncertain intent, or a failed delivery", () => {
    expect(itemCovered(awaiting("terminal"), message(), asked(null), NOW)).toBe(false);
    expect(itemCovered(question, { ...message(), uncertain: true }, asked(null), NOW)).toBe(false);
    expect(itemCovered(question, message(makeReceipt({ components: { ...makeReceipt().components, delivered: false } })), asked(null), NOW)).toBe(false);
  });
  it("covers a row only when every owner item is covered, and the header count skips it", () => {
    const d = makeDetail("a", { asks: [makeAsk("k")], orchestrator: orchestrator({ awaiting_owner: [ask, question] }) });
    expect(rowCovered({ items: [ask, question], detail: d }, { action: "answer", body: { ask_key: "k" } }, NOW)).toBe(false);
    expect(rowCovered({ items: [], detail: d }, message(), NOW)).toBe(false);
    const fleet = makeFleet([makeCard("a", { status: "waiting_owner", awaiting_count: 1 }), makeCard("b", { status: "waiting_owner" })]);
    const rows = buildInbox(fleet, { a: makeDetail("a", { orchestrator: orchestrator({ awaiting_owner: [question] }) }) }, { a: message() });
    expect(rows.find((row) => row.key === "a")!.covered).toBe(true);
    expect(needCount(rows)).toBe(1);
  });
});

describe("nextNeedsYou", () => {
  const row = (key: string, group: "needs" | "running", covered = false) => ({ key, group, covered }) as InboxRow;
  it("takes the next uncovered row after the current one, wrapping, never the current one", () => {
    const rows = [row("a", "needs"), row("b", "needs", true), row("c", "needs"), row("r", "running")];
    expect(nextNeedsYou(rows, "a")).toBe("c");
    expect(nextNeedsYou(rows, "c")).toBe("a");
    expect(nextNeedsYou(rows, "r")).toBe("a");
    expect(nextNeedsYou(rows, "gone")).toBe("a");
    expect(nextNeedsYou([row("a", "needs"), row("b", "needs", true)], "a")).toBeNull();
    expect(nextNeedsYou([], "a")).toBeNull();
  });
});

describe("defaultSelection (§3.9)", () => {
  const running = (key: string, at: string | null) => makeDetail(key, { orchestrator: orchestrator({ evidence_at: at }) });
  it("picks the most recently active Running session when key order differs from activity order", () => {
    const fleet = makeFleet([makeCard("a"), makeCard("b"), makeCard("c", { stage: stageFacts({ context_updated_at: "2026-12-04T11:58:00Z" }) })]);
    const rows = buildInbox(fleet, { a: running("a", "2026-12-04T10:00:00Z"), b: running("b", "2026-12-04T11:00:00Z"), c: running("c", null) });
    expect(defaultSelection(fleet, rows, null, {})).toBe("c");
  });
  it("prefers the first Needs-you row", () => {
    const fleet = makeFleet([makeCard("a"), makeCard("b", { status: "waiting_owner" })]);
    expect(defaultSelection(fleet, buildInbox(fleet, {}), null, {})).toBe("b");
  });
  it("keeps a live stored selection, and a departed one only while its intent is open", () => {
    const fleet = makeFleet([makeCard("a"), makeCard("b", { status: "waiting_owner" })]);
    const rows = buildInbox(fleet, {});
    expect(defaultSelection(fleet, rows, "a", {})).toBe("a");
    expect(defaultSelection(fleet, rows, "gone", { gone: { action: "message", body: {}, uncertain: true } })).toBe("gone");
    expect(defaultSelection(fleet, rows, "gone", { gone: { action: "message", body: {} } })).toBe("gone");
    expect(defaultSelection(fleet, rows, "gone", { gone: { action: "message", body: {}, receipt: makeReceipt() } })).toBe("b");
    expect(defaultSelection(fleet, rows, "gone", {})).toBe("b");
  });
  it("falls back to the first key, and does nothing when tmux could not be read or nothing is live", () => {
    const fleet = makeFleet([makeCard("b"), makeCard("a")]);
    expect(defaultSelection(fleet, buildInbox(fleet, {}), null, {})).toBe("a");
    expect(defaultSelection({ ...fleet, tmux_state: "unavailable" }, buildInbox(fleet, {}), null, {})).toBeNull();
    expect(defaultSelection(makeFleet([]), [], null, {})).toBeNull();
  });
});

describe("cc-worker-live-activity: worker seats never change grouping", () => {
  it("a seat at a prompt does not put its session in Needs you", () => {
    const seat = { pane: 1, label: "codex-a", state: "at_prompt" as const, reason: "permission" as const };
    const workers = { observed_at: NOW, server_now: NOW, inventory_ok: true, seats: [seat] };
    const plain = makeCard("a");
    const fleet = makeFleet([makeCard("a", { workers })]);
    const [row] = buildInbox(fleet, {});
    const [before] = buildInbox(makeFleet([plain]), {});
    expect(row!.group).toBe(before!.group);
    expect(row!.group).not.toBe("needs");
    expect(needCount(buildInbox(fleet, {}))).toBe(0);
  });
});
