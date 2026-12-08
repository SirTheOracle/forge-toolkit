import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import Inbox from "../Inbox";
import { buildInbox } from "../../inbox";
import type { CoverIntent } from "../../inbox";
import { awaiting, makeAsk, makeCard, makeDetail, makeFleet, orchestrator } from "../../test-fixtures";
import type { BoardItem, FleetSnapshot, SessionDetailView } from "../../types";

const hot: BoardItem = { condition: "NEEDS-ASK", row_class: "hot", state: "needs-input", msg: "m",
  slug: null, stage: null, acked: false, session: null, root: "/p/a", label: "a" };

function show(fleet: FleetSnapshot, details: Record<string, SessionDetailView> = {}, intents: Record<string, CoverIntent> = {},
  selected: string | null = null, onSelect = vi.fn()) {
  return render(<Inbox fleet={fleet} rows={buildInbox(fleet, details, intents)} selected={selected} onSelect={onSelect} />);
}

describe("Inbox", () => {
  it("renders an empty fleet distinctly from an unknown one", () => {
    const { rerender } = render(<Inbox fleet={makeFleet([])} rows={[]} selected={null} onSelect={vi.fn()} />);
    expect(screen.getByText("No live Forge sessions.")).toBeInTheDocument();
    rerender(<Inbox fleet={{ ...makeFleet([]), tmux_state: "unavailable" }} rows={[]} selected={null} onSelect={vi.fn()} />);
    expect(screen.getByText(/Fleet unknown/)).toBeInTheDocument();
  });

  it("says it is loading until the first coherent pair", () => {
    render(<Inbox fleet={makeFleet([makeCard("a")])} rows={null} selected={null} onSelect={vi.fn()} />);
    expect(screen.getByText("Loading sessions…")).toBeInTheDocument();
  });

  it("shows two groups, and a quiet line when nothing needs the owner", () => {
    show(makeFleet([makeCard("a"), makeCard("b", { status: "idle" })]));
    expect(screen.getByRole("heading", { name: "Needs you" })).toBeInTheDocument();
    expect(screen.getByText("Nothing needs you right now.")).toBeInTheDocument();
    const running = screen.getByRole("region", { name: "Running without you" });
    expect(within(running).getAllByRole("button")).toHaveLength(2);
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

  it("keeps an alert-only session under Running with its alert suffix, and its state word", () => {
    show(makeFleet([makeCard("a", { status: "idle", attention_count: 1, board_items: [hot] })]));
    const running = screen.getByRole("region", { name: "Running without you" });
    expect(within(running).getByText(/1 alert/)).toHaveAttribute("title", "NEEDS-ASK: m");
    expect(within(running).getByText("idle")).toBeInTheDocument();
    expect(screen.getByText("Nothing needs you right now.")).toBeInTheDocument();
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

  it("tags a row with its project, in the title and as a small tag, without changing its name", () => {
    const fleet = makeFleet([makeCard("a"), makeCard("b", { status: "idle" })]);
    render(<Inbox fleet={fleet} rows={buildInbox(fleet, {}, {})} selected={null} onSelect={vi.fn()} projectNames={{ a: "forge-toolkit" }} />);
    const row = screen.getByRole("button", { name: /^a · / });
    expect(row.getAttribute("title")).toContain("project: forge-toolkit");
    expect(within(row).getByText("forge-toolkit")).toHaveClass("row-project");
    expect(screen.getByRole("button", { name: /^b · / }).getAttribute("title")).not.toContain("project:");
  });

  it("renders a root notice without offering a session action", () => {
    render(<Inbox fleet={{ ...makeFleet([]), root_notices: [{ root: "/p/orphan", label: "orphan",
      detail: "Project-scoped evidence only", board_items: [] }] }} rows={[]} selected={null} onSelect={vi.fn()} />);
    expect(screen.getByText(/orphan \(project evidence\)/)).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("keeps root notices at the foot of a non-empty inbox", () => {
    const fleet = { ...makeFleet([makeCard("a")]), root_notices: [{ root: "/p/orphan", label: "orphan",
      detail: "Project-scoped evidence only", board_items: [] }] };
    show(fleet);
    expect(screen.getByText(/orphan \(project evidence\)/)).toBeInTheDocument();
    expect(screen.getAllByRole("button")).toHaveLength(1);
  });
});
