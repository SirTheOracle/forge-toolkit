import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import Inbox, { RootNotices } from "../Inbox";
import type { InboxFilter } from "../Inbox";
import { buildInbox } from "../../inbox";
import type { CoverIntent } from "../../inbox";
import { memberships } from "../../scope";
import { awaiting, makeAsk, makeCard, makeDetail, makeFleet, orchestrator, stageFacts } from "../../test-fixtures";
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
    expect(stop).toHaveTextContent("Stop");
    expect(stop).toHaveAttribute("title", expect.stringMatching(/does not kill tmux/));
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

  it("renders a root notice without offering a session action", () => {
    render(<RootNotices fleet={{ ...makeFleet([]), root_notices: [{ root: "/p/orphan", label: "orphan",
      detail: "Project-scoped evidence only", board_items: [] }] }} />);
    expect(screen.getByText(/orphan \(project evidence\)/)).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
  });
});
