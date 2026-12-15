import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import Inbox from "../Inbox";
import type { InboxFilter } from "../Inbox";
import { buildInbox } from "../../inbox";
import type { CoverIntent } from "../../inbox";
import { memberships } from "../../scope";
import { awaiting, makeAsk, makeCard, makeDetail, makeFleet, makeInitiative, orchestrator, stageFacts } from "../../test-fixtures";
import type { BoardItem, FleetSnapshot, SessionDetailView } from "../../types";

const hot: BoardItem = { condition: "NEEDS-ASK", row_class: "hot", state: "needs-input", msg: "m",
  slug: null, stage: null, acked: false, session: null, root: "/p/a", label: "a" };

function show(fleet: FleetSnapshot, details: Record<string, SessionDetailView> = {}, intents: Record<string, CoverIntent> = {},
  selected: string | null = null, onSelect = vi.fn(), filter: InboxFilter = "all", extra: Partial<Parameters<typeof Inbox>[0]> = {}) {
  return render(<Inbox fleet={fleet} rows={buildInbox(fleet, details, intents)} selected={selected} onSelect={onSelect}
    filter={filter} onFilter={vi.fn()} {...extra} />);
}
const list = () => screen.getByRole("list", { name: "Sessions" });

describe("Inbox", () => {
  it("shows a worker prompt in the Running headline without an answer control", () => {
    const text = "A worker (w1.p2) is waiting: Trust this folder?";
    const fleet = makeFleet([makeCard("a", { awaiting_count: 1 })]);
    const notice = awaiting("terminal", { pane_label: "pane w1.p2", text, evidence: "screen",
      question: null, answerable: false, options: ["Trust", "Cancel"] });
    const detail = makeDetail("a", { orchestrator: orchestrator({ awaiting_owner: [notice] }) });
    show(fleet, { a: detail });
    const row = within(list()).getByRole("button", { name: /Trust this folder/ });
    expect(row).toHaveTextContent(text);
    expect(row.closest("li")).toHaveAttribute("data-group", "running");
    expect(within(list()).queryByRole("button", { name: "Trust" })).toBeNull();
    expect(within(list()).queryByRole("button", { name: "Cancel" })).toBeNull();
  });

  it("shows an unattributed terminal prompt even without a session card and removes it on refresh", () => {
    const empty = makeFleet([]);
    const fleet = { ...empty, unattributed_prompt_rows: [{ session: "forge-blank", pane: "2", window: "1",
      pane_id: "%40", source: "screen" as const, prompt_text: "Trust this folder?" }] };
    const props = { rows: [], selected: null, onSelect: vi.fn(), filter: "needs" as const, onFilter: vi.fn() };
    const { rerender } = render(<Inbox {...props} fleet={fleet} />);
    const notices = screen.getByRole("list", { name: "Terminal prompts without a project root" });
    expect(within(notices).getByText("forge-blank · w1.p2")).toBeInTheDocument();
    expect(within(notices).getByText("Trust this folder?")).toHaveAttribute("title", "screen");
    expect(within(notices).queryByRole("button")).toBeNull();
    expect(screen.getByRole("button", { name: "Needs you 1" })).toBeInTheDocument();
    rerender(<Inbox {...props} fleet={empty} />);
    expect(screen.queryByRole("list", { name: "Terminal prompts without a project root" })).toBeNull();
  });

  it("renders an empty fleet distinctly from an unknown one", () => {
    const { rerender } = render(<Inbox fleet={makeFleet([])} rows={[]} selected={null} onSelect={vi.fn()} filter="all" onFilter={vi.fn()} />);
    expect(screen.getByText("No live Forge sessions.")).toBeInTheDocument();
    rerender(<Inbox fleet={{ ...makeFleet([]), tmux_state: "unavailable" }} rows={[]} selected={null} onSelect={vi.fn()} filter="all" onFilter={vi.fn()} />);
    expect(screen.getByText(/Fleet unknown/)).toBeInTheDocument();
  });

  it("says it is loading until the first coherent pair", () => {
    render(<Inbox fleet={makeFleet([makeCard("a")])} rows={null} selected={null} onSelect={vi.fn()} filter="all" onFilter={vi.fn()} />);
    expect(screen.getByText("Loading sessions…")).toBeInTheDocument();
  });

  it("is one list with All sessions and Needs you filters; the quiet line belongs to Needs you", () => {
    const onFilter = vi.fn();
    const fleet = makeFleet([makeCard("a"), makeCard("b", { status: "idle" })]);
    const ui = render(<Inbox fleet={fleet} rows={buildInbox(fleet, {})} selected={null} onSelect={vi.fn()} filter="all" onFilter={onFilter} />);
    expect(screen.queryByRole("region")).toBeNull();
    expect(within(list()).getAllByRole("button")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "All sessions" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: /^Needs you/ }));
    expect(onFilter).toHaveBeenCalledWith("needs");
    ui.rerender(<Inbox fleet={fleet} rows={buildInbox(fleet, {})} selected={null} onSelect={vi.fn()} filter="needs" onFilter={onFilter} />);
    expect(screen.getByText("Nothing needs you right now.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Needs you/ })).toHaveTextContent("Needs you 0");
  });

  it("shows the full stage and state text in the mock's casing and tones", () => {
    show(makeFleet([makeCard("a", { status: "queued", stage: stageFacts({ session_pending_stage: "coding" }) }),
      makeCard("b", { status: "waiting_work" }), makeCard("c", { status: "unknown" })]));
    expect(screen.getByText("coding · Queued")).toHaveAttribute("data-tone", "work");
    expect(screen.getByText("Waiting on background work")).toHaveAttribute("data-tone", "wait");
    expect(screen.getByText("Unconfirmed")).toHaveAttribute("data-tone", "");
  });

  it("builds the Needs-you row anatomy, name first in the accessible name", () => {
    const fleet = makeFleet([makeCard("a", { open_ask_count: 1, awaiting_count: 2, stage: { ...makeCard("a").stage, active_pipeline: "alpha" } })]);
    const detail = makeDetail("a", { asks: [makeAsk("k", { slug: "alpha", stage: "coding" })],
      orchestrator: orchestrator({ awaiting_owner: [awaiting("ask", { ask_key: "k" }), awaiting("message")] }) });
    show(fleet, { a: detail });
    const row = screen.getByRole("button", { name: /^a · alpha · Question: Choose a path$/ });
    expect(within(row).getByText("Question")).toBeInTheDocument();
    expect(within(row).getByText("1h")).toHaveAttribute("title", "Waiting since the question was asked");
    expect(within(row).getByText(/alpha · coding/)).toBeInTheDocument();
    expect(within(row).getByText(/\+1 more/)).toBeInTheDocument();
  });

  it("omits the wait when it is unknown and says Reply sent when the row is covered", () => {
    const fleet = makeFleet([makeCard("a", { status: "waiting_owner", awaiting_count: 1 })]);
    const detail = makeDetail("a", { orchestrator: orchestrator({ awaiting_owner: [awaiting("message")] }) });
    const { unmount } = show(fleet, { a: detail });
    expect(screen.queryByText(/\d+[mhd]$/)).toBeNull();
    expect(screen.queryByText("Reply sent")).toBeNull();
    unmount();
    show(fleet, { a: detail }, { a: { action: "message", body: { text: "x" } } });
    expect(screen.getByText("Reply sent")).toBeInTheDocument();
  });

  it("keeps an alert-only session out of Needs you with its alert cue, and its state word", () => {
    show(makeFleet([makeCard("a", { status: "idle", attention_count: 1, board_items: [hot] })]));
    const row = within(list()).getByRole("button", { name: /^a · / }).closest("li")!;
    expect(row).toHaveAttribute("data-group", "running");
    expect(within(row).getByText(/1 alert/)).toHaveAttribute("title", "NEEDS-ASK: m");
    expect(within(row).getByText("Idle")).toBeInTheDocument();
  });

  it("gives a Needs-you row a needs accent, its reason in the status slot and the need as its preview (D8)", () => {
    const fleet = makeFleet([makeCard("a", { open_ask_count: 1, awaiting_count: 1 })]);
    const detail = makeDetail("a", { asks: [makeAsk("k")], orchestrator: orchestrator({ awaiting_owner: [awaiting("ask", { ask_key: "k" })] }) });
    show(fleet, { a: detail });
    const row = screen.getByRole("button", { name: /^a · / });
    expect(row.closest("li")).toHaveAttribute("data-group", "needs");
    expect(within(row).getByText("Question").closest(".fi-status")).toHaveAttribute("data-tone", "needs");
    expect(row.querySelector(".fi-preview")).toHaveTextContent("Choose a path");
  });

  it("puts Stop on the selected row only, as its own control that names that session", () => {
    const onStop = vi.fn();
    const onSelect = vi.fn();
    show(makeFleet([makeCard("a"), makeCard("b")]), {}, {}, "b", onSelect, "all", { onStop, stopDisabled: () => false });
    expect(screen.getAllByRole("button", { name: /^Request stop for/ })).toHaveLength(1);
    const stop = screen.getByRole("button", { name: "Request stop for b" });
    expect(stop).toHaveTextContent("Stop pipeline");
    expect(stop).toHaveAttribute("title", expect.stringMatching(/The session and its workers stay open/));
    fireEvent.click(stop);
    expect(onStop).toHaveBeenCalledWith("b");
    expect(onSelect).not.toHaveBeenCalled();
  });

  it("disables Stop while the session cannot act", () => {
    show(makeFleet([makeCard("a")]), {}, {}, "a", vi.fn(), "all", { onStop: vi.fn(), stopDisabled: () => true });
    expect(screen.getByRole("button", { name: "Request stop for a" })).toBeDisabled();
  });

  it("labels a test session Test and keeps its full preview in the tooltip", () => {
    const card = makeCard("t", { status_text: "A long live activity line. ".repeat(8) });
    show(makeFleet([{ ...card, identity: { ...card.identity, ephemeral: true } }]));
    const row = screen.getByRole("button", { name: /^t · / });
    expect(within(row).getByText("Test")).toBeInTheDocument();
    expect(within(row).getByText("No project")).toHaveClass("row-project");
    expect(row.querySelector(".fi-preview")).toHaveAttribute("title", card.status_text);
  });

  it("marks a partial startup and the selected row, and selects on click", () => {
    const onSelect = vi.fn();
    show(makeFleet([makeCard("a", { partial_startup: true }), makeCard("b")]), {}, {}, "b", onSelect);
    expect(screen.getByText(/partial startup/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^b · / })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: /^a · / })).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(screen.getByRole("button", { name: /^a · / }));
    expect(onSelect).toHaveBeenCalledWith("a");
  });

  it("puts a repository alias in the row title, never in place of the name", () => {
    const card = makeCard("a");
    show(makeFleet([{ ...card, identity: { ...card.identity, label: "sibling-worktree", repo_alias: "myrepo" } }]));
    const row = screen.getByRole("button", { name: /^a · / });
    expect(row.getAttribute("title")).toContain("sibling-worktree");
    expect(row.getAttribute("title")).toContain("repo: myrepo");
  });

  it("badges a row with its project, in the title and as a labelled accent chip, without changing its name", () => {
    const fleet = makeFleet([makeCard("a"), makeCard("b", { status: "idle" })], { projects: { state: "ok", detail: "",
      items: [{ id: "p-aaaaaaaaaaaa", name: "forge-toolkit", directory: "/p", origin: "seed", launchable: true, launch_blocker: "",
        members: [{ session_key: "a", location: "root", source: "repo" }] }], unassigned: [] } });
    show(fleet, {}, {}, null, vi.fn(), "all", { members: memberships(fleet) });
    const row = screen.getByRole("button", { name: /^a · / });
    expect(row.getAttribute("title")).toContain("project: forge-toolkit");
    expect(within(row).getByText("forge-toolkit")).toHaveClass("row-project", "fi-blue");
    expect(screen.getByRole("button", { name: /^b · / }).getAttribute("title")).not.toContain("project:");
    expect(within(screen.getByRole("button", { name: /^b · / })).getByText("No project")).toBeInTheDocument();
  });
});

describe("Inbox: the initiative on its row (cc-initiative-progress-bar S12)", () => {
  it("names the initiative VISIBLY beside each bar in BOTH groups; an ask row keeps the ask's attribution (R3, U1)", () => {
    const initiative = makeInitiative();
    const fleet = makeFleet([
      makeCard("a", { open_ask_count: 1, awaiting_count: 1, initiative, stage: stageFacts({ active_pipeline: "alpha" }) }),
      makeCard("b", { initiative, stage: stageFacts({ active_pipeline: "beta" }) }),
      makeCard("c", { open_ask_count: 1, awaiting_count: 1, initiative, stage: stageFacts({ active_pipeline: "gamma" }) })]);
    const asked = makeDetail("a", { asks: [makeAsk("k", { slug: "alpha", stage: "coding" })],
      orchestrator: orchestrator({ awaiting_owner: [awaiting("ask", { ask_key: "k" })] }) });
    const unattributed = makeDetail("c", { asks: [makeAsk("m", { slug: null, stage: null })],
      orchestrator: orchestrator({ awaiting_owner: [awaiting("ask", { ask_key: "m" })] }) });
    show(fleet, { a: asked, c: unattributed });
    for (const [name, group, own] of [["a", "needs", "alpha"], ["b", "running", "qf"], ["c", "needs", "qf"]] as const) {
      const row = screen.getByRole("button", {
        name: new RegExp(`^${name} · ${own} · .* · initiative qf \\(Quick fix\\): 1 of 3 steps$`) });
      expect(row.closest("li")).toHaveAttribute("data-group", group);
      // The bar's and count's only enclosing group is .fi-initiative, whose FIRST child is the visible name.
      const groupEl = row.querySelector(".fi-row-meta > .fi-initiative") as HTMLElement;
      expect(groupEl).not.toBeNull();
      expect(Array.from(groupEl.children).map((c) => c.className)).toEqual(["fi-initiative-name", "initiative-mini"]);
      expect(groupEl.children[0]).toHaveTextContent(/^qf$/);
      expect(groupEl.children[0]).toHaveAttribute("title", "Quick fix");
      expect(groupEl.textContent).toBe("qf1 of 3");                       // name, then count: visible text
      const mini = groupEl.children[1] as HTMLElement;
      expect(mini.querySelectorAll(".initiative-seg")).toHaveLength(3);
      expect(mini.querySelectorAll('.initiative-seg[data-state="done"]')).toHaveLength(1);
      expect(groupEl.previousElementSibling).toHaveClass("fi-status");
      expect(row.querySelectorAll(".initiative-mini")).toHaveLength(1);
    }
    // The ask row's own visible slug and stage are still the ask's; the unattributed row shows the initiative.
    const askStatus = screen.getByRole("button", { name: /^a · / }).querySelector(".fi-status")!;
    expect(askStatus).toHaveTextContent("alpha · coding");
    expect(askStatus).not.toHaveTextContent("qf");
    expect(screen.getByRole("button", { name: /^c · / }).querySelector(".fi-status")).toHaveTextContent("qf");
  });

  it("renders a plan-less row byte-identically: field absent, null, or an empty plan", () => {
    const html = (over: Partial<Parameters<typeof makeCard>[1]>) => {
      const { container, unmount } = show(makeFleet([makeCard("a", { stage: stageFacts({ active_pipeline: "alpha" }), ...over })]));
      const out = container.innerHTML;
      unmount();
      return out;
    };
    const absent = html({});
    expect(html({ initiative: null })).toBe(absent);
    expect(html({ initiative: makeInitiative({ total: 0, done: 0 }) })).toBe(absent);
    expect(absent).not.toMatch(/initiative|\d+ of \d+/);
  });
});
