import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Inbox from "../Inbox";
import WorkerRow from "../WorkerRow";
import { buildInbox } from "../../inbox";
import { makeCard, makeFleet } from "../../test-fixtures";
import type { WorkerActivity, WorkersBlock } from "../../types";
import { resetReceipts } from "../../workers";

const T = Date.parse("2026-12-14T12:00:00.000Z");
const at = (ms: number) => new Date(T + ms).toISOString();
const seat = (over: Partial<WorkerActivity> = {}): WorkerActivity => ({ pane: 1, label: "claude-opus", agent: "claude",
  state: "idle", kind: "none", reason: null, line: "", since: null, observed_at: at(0), witness: "screen", ...over });
const block = (seats: WorkerActivity[], over: Partial<WorkersBlock> = {}): WorkersBlock =>
  ({ observed_at: at(0), server_now: at(1000), inventory_ok: true, seats, ...over });
const four = (states: Partial<WorkerActivity>[]) =>
  ["claude-opus", "claude-sonnet", "codex-a", "codex-b"].map((label, i) => seat({ label, pane: i + 1, ...states[i] }));

beforeEach(() => { resetReceipts(); vi.useFakeTimers(); vi.setSystemTime(T + 1000); });
afterEach(() => vi.useRealTimers());

describe("WorkerRow", () => {
  it("is absent without a block or seats", () => {
    const { container, rerender } = render(<WorkerRow block={null} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<WorkerRow block={block([])} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("summarizes work and prompts while closed and discloses exact seat evidence", () => {
    const options = block(four([{ state: "working", kind: "turn" },
      { state: "at_prompt", reason: "permission", line: "Shell request awaiting approval" }]));
    const onOpenChange = vi.fn();
    const ui = render(<WorkerRow block={options} onOpenChange={onOpenChange} />);
    const toggle = screen.getByRole("button", { name: "Worker activity · 1 working, 1 at a prompt" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("region", { name: "Workers" })).toBeNull();
    fireEvent.click(toggle);
    expect(onOpenChange).toHaveBeenCalledWith(true);
    ui.rerender(<WorkerRow block={options} open onOpenChange={onOpenChange} />);
    const tray = screen.getByRole("region", { name: "Workers" });
    expect(toggle).toHaveAttribute("aria-controls", tray.id);
    expect(tray).toHaveTextContent("Shell request awaiting approval");
    expect(tray).toHaveTextContent("Respond in this worker’s tmux pane.");
    expect(tray.querySelector("time")).toHaveAttribute("datetime", at(0));
  });

  it("qualifies idle counts with freshness and inventory", () => {
    const idle = four([]);
    const ui = render(<WorkerRow block={block(idle)} />);
    expect(screen.getByRole("button", { name: "Worker activity · 4 idle" })).toBeVisible();
    act(() => vi.advanceTimersByTime(7000));
    expect(screen.getByRole("button", { name: "Worker activity · No live reading" })).toBeVisible();
    ui.rerender(<WorkerRow block={block([], { inventory_ok: false })} />);
    expect(screen.getByRole("button", { name: "Worker activity · Inventory unavailable" })).toBeVisible();
    ui.rerender(<WorkerRow block={block(four([{ state: "unconfirmed" }]), { server_now: at(7000) })} />);
    expect(screen.getByRole("button", { name: "Worker activity · Workers" })).toBeVisible();
  });

  it("is a labelled list of four seats, each one phrase, traces hidden from assistive tech", () => {
    render(<WorkerRow open block={block(four([{ state: "working", kind: "turn", since: at(-240_000) },
      { state: "at_prompt", reason: "question" }, { state: "idle" }, { state: "not_running", reason: "agent_exited" }]))} />);
    const list = within(screen.getByRole("region", { name: "Workers" })).getByRole("list");
    const items = within(list).getAllByRole("listitem");
    expect(items.map((li) => li.getAttribute("aria-label"))).toEqual([
      "claude-opus: working, 4 minutes", "claude-sonnet: at a question",
      "codex-a: idle", "codex-b: not running in its pane"]);
    for (const li of items) expect(li.querySelector(".worker-trace")).toHaveAttribute("aria-hidden", "true");
    expect(items.map((li) => li.querySelector(".worker-trace")!.getAttribute("data-moving"))).toEqual(["true", "false", "false", "false"]);
  });

  it("V-F1: the state cell carries a title with the full word (+ meta), a fallback for any state the layout cannot fit", () => {
    render(<WorkerRow open block={block(four([{ state: "working", kind: "background", since: at(-60_000) },
      { state: "idle" }, { state: "not_running", reason: "agent_exited" }, { state: "unconfirmed", reason: "unreadable" }]))} />);
    const titleOf = (label: string) => screen.getByText(label).closest(".worker-seat")!.querySelector(".worker-state")!.getAttribute("title");
    expect(titleOf("claude-opus")).toBe("Working · background · 1 min · Background command");
    expect(titleOf("claude-sonnet")).toBe("Idle");
    expect(titleOf("codex-a")).toBe("Not running in its pane");
  });

  it("cc-worker-idle-since: a seat with no since renders the bare state word and speaks no duration", () => {
    render(<WorkerRow open block={block(four([{ state: "idle", since: null }, { state: "working", kind: "turn", since: null },
      { state: "idle", since: at(-120_000) }, { state: "at_prompt", reason: "permission", since: null }]))} />);
    const seatOf = (label: string) => screen.getByText(label).closest(".worker-seat")!;
    const titleOf = (label: string) => seatOf(label).querySelector(".worker-state")!.getAttribute("title");
    expect(titleOf("claude-opus")).toBe("Idle");
    expect(titleOf("claude-sonnet")).toBe("Working");
    expect(titleOf("codex-a")).toBe("Idle · 2 min");
    expect(titleOf("codex-b")).toBe("At a permission prompt");
    const items = within(screen.getByRole("region", { name: "Workers" })).getAllByRole("listitem");
    expect(items.map((li) => li.getAttribute("aria-label"))).toEqual([
      "claude-opus: idle", "claude-sonnet: working", "codex-a: idle, 2 minutes", "codex-b: at a permission prompt"]);
    for (const label of ["claude-opus", "claude-sonnet", "codex-b"]) expect(seatOf(label).querySelector(".worker-state")?.textContent).not.toMatch(/\d/);
  });

  it("only a fresh working turn moves; background and sub-agents are still", () => {
    render(<WorkerRow open block={block(four([{ state: "working", kind: "background" }, { state: "working", kind: "agents" },
      { state: "working", kind: "turn" }, { state: "unconfirmed", reason: "unreadable" }]))} />);
    const traces = Array.from(document.querySelectorAll(".worker-trace"));
    expect(traces.map((t) => [t.getAttribute("data-trace"), t.getAttribute("data-moving")])).toEqual([
      ["background", "false"], ["agents", "false"], ["turn", "true"], ["unconfirmed", "false"]]);
  });

  it("goes stale with no new block: every seat reads No live reading, nothing moves", () => {
    render(<WorkerRow open block={block(four([{ state: "working", kind: "turn" }, { state: "working", kind: "background" },
      { state: "at_prompt", reason: "permission" }, { state: "idle" }]))} />);
    expect(screen.getAllByText("Working")).toHaveLength(1);
    act(() => { vi.advanceTimersByTime(7000); });
    expect(screen.queryByText("Working")).toBeNull();
    expect(within(screen.getByRole("region", { name: "Workers" })).getAllByText("No live reading")).toHaveLength(4);
    expect(document.querySelector('[data-moving="true"]')).toBeNull();
  });

  it("announces only on entering at_prompt", () => {
    const live = () => document.querySelector('[aria-live="polite"]')!;
    const { rerender } = render(<WorkerRow open block={block(four([{ state: "at_prompt", reason: "permission" }, {}, {}, {}]))} />);
    expect(live()).toHaveTextContent("");                                         // first sight: silent
    rerender(<WorkerRow open block={block(four([{ state: "working", kind: "turn" }, {}, {}, {}]), { server_now: at(1500) })} />);
    rerender(<WorkerRow open block={block(four([{ state: "idle" }, {}, {}, {}]), { server_now: at(1600) })} />);
    expect(live()).toHaveTextContent("");                                         // working <-> idle: silent
    rerender(<WorkerRow open block={block(four([{}, { state: "at_prompt", reason: "question" }, {}, {}]), { server_now: at(1700) })} />);
    expect(live()).toHaveTextContent("claude-sonnet is at a question");
  });
});

describe("inbox summary (static)", () => {
  const show = (workers: WorkersBlock | null) => {
    const fleet = makeFleet([makeCard("a", { workers })]);
    return render(<Inbox fleet={fleet} rows={buildInbox(fleet, {})} selected={null} onSelect={vi.fn()} filter="all" onFilter={vi.fn()} />);
  };
  const row = () => screen.getByRole("button", { name: /^a · / });

  it("names working and at-a-prompt seats in the row and its accessible name", () => {
    show(block(four([{ state: "working", kind: "turn" }, { state: "working", kind: "background" }, { state: "at_prompt", reason: "permission" }, {}])));
    expect(row().querySelector(".row-workers")).toHaveTextContent("2 working, 1 at a prompt");
    expect(row().querySelector(".row-workers-prompt")).toHaveTextContent("1 at a prompt");
    expect(row().getAttribute("aria-label")).toMatch(/ · Workers: 2 working, 1 at a prompt$/);
  });

  it("is byte-identical to today's row when workers are absent, idle only, or stale", () => {
    const html = (workers: WorkersBlock | null) => { const { container, unmount } = show(workers); const out = container.innerHTML; unmount(); return out; };
    const absent = html(null);
    expect(html(block(four([{}, {}, {}, {}])))).toBe(absent);
    resetReceipts();
    expect(html(block(four([{ state: "working", kind: "turn" }, {}, {}, {}]), { observed_at: at(-9000) }))).toBe(absent);
  });
});
