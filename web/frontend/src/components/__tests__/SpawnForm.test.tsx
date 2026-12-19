import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { ComponentProps } from "react";
import SpawnForm, { NAME_RULE, blockerReason, nameValid, suggestName } from "../SpawnForm";
import type { DormantQuery } from "../SpawnForm";
import { ApiProblem } from "../../api";
import type { DormantSession, DormantSessions, FleetSnapshot, ProjectView } from "../../types";

// cc-start-session-picker §UI Design: the two choices, every state's exact copy, and the row.
// Vitest runs with css: false, so layout (hover colour, narrow stacking) is checked in QA screenshots.

const A = "p-aaaaaaaaaaaa";
const B = "p-bbbbbbbbbbbb";
const NOW = "2026-12-16T17:00:00Z";

const project = (over: Partial<ProjectView> = {}): ProjectView => ({
  id: A, name: "fixture", directory: "/Users/me/fixture", origin: "user", members: [], launchable: true,
  launch_blocker: "", ...over });

function snap(over: { items?: ProjectView[]; mutations_enabled?: boolean; tmux_state?: "ok" | "unavailable" } = {}): FleetSnapshot {
  return {
    mutations_enabled: over.mutations_enabled ?? true,
    tmux_state: over.tmux_state ?? "ok",
    generated_at: NOW,
    projects: { state: "ok", detail: "", items: over.items ?? [project()], unassigned: [] },
  } as unknown as FleetSnapshot;
}

const row = (name: string, over: Partial<DormantSession> = {}): DormantSession => ({
  name, branch: "forge/" + name, last_activity: "2026-12-16T15:00:00Z", status: "dormant", reason: null, ...over });

const listing = (items: DormantSession[], over: Partial<DormantSessions> = {}): DormantSessions => ({
  project_id: A, state: "ok", detail: "", items, inventory_revision: 7, ...over });

const query = (over: Partial<DormantQuery> = {}): DormantQuery => ({
  status: "success", data: listing([row("fixture-1"), row("api-spike", { branch: "feat/payments-retry",
    last_activity: "2026-12-13T17:00:00Z" })]), error: null, refetch: vi.fn(), ...over });

type Props = ComponentProps<typeof SpawnForm>;
function props(over: Partial<Props> = {}): Props {
  return {
    snapshot: snap(), projectId: A, onProject: vi.fn(), name: "", onName: vi.fn(), busy: false, onStart: vi.fn(),
    dormant: query(), onResume: vi.fn(async () => true), now: NOW, ...over,
  };
}
const view = (over: Partial<Props> = {}) => render(<SpawnForm {...props(over)} />);
const startButton = () => screen.getByRole("button", { name: "Start session" });
const resumeZone = () => screen.getByRole("region", { name: "Resume a session" });

describe("SpawnForm: the two choices", () => {
  it("keeps the dialog's names and shows two labelled zones with a count", () => {
    view();
    expect(screen.getByRole("region", { name: "Start a new session" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Start a new session", level: 2 })).toBeInTheDocument();
    expect(screen.getByLabelText("Spawn project")).toHaveValue(A);
    expect(screen.getByRole("heading", { name: "Resume a session", level: 3 })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Start a new one" })).toBeInTheDocument();
    expect(within(resumeZone()).getByText("2 not running", { selector: ".spawn-count" })).toBeInTheDocument();
    expect(within(resumeZone()).getByText("2 not running", { selector: "[aria-live]" })).toBeInTheDocument();
    expect(screen.getByLabelText("Spawn name")).toHaveAttribute("placeholder", "Leave blank to name it automatically");
    expect(screen.getByText(/^Name \(optional\)/)).toBeInTheDocument();
    expect(startButton()).toHaveClass("spawn-start");
    expect(startButton()).toBeEnabled();
  });

  it("renders each row's name, branch and relative last activity in a <time> that says it is a file time", () => {
    view();
    const list = screen.getByRole("list", { name: "Sessions not running in fixture" });
    const [first, second] = within(list).getAllByRole("listitem");
    expect(first).toHaveTextContent("fixture-1");
    expect(first).toHaveTextContent("forge/fixture-1");
    const time = first!.querySelector("time")!;
    expect(time).toHaveAttribute("datetime", "2026-12-16T15:00:00Z");
    expect(time).toHaveTextContent("last active 2h ago");
    expect(time.getAttribute("title")).toMatch(/, from file times in the worktree$/);
    expect(second).toHaveTextContent("feat/payments-retry");
    expect(second!.querySelector("time")).toHaveTextContent("3d ago");
    expect(within(first!).getByTitle("forge/fixture-1")).toBeInTheDocument();          // full branch on hover
    expect(first!.textContent).not.toContain("·");                                      // no middle-dot meta strings
  });

  it("says when no activity is recorded, when the branch is unknown, and shows a detached HEAD", () => {
    view({ dormant: query({ data: listing([row("x", { last_activity: null, branch: null }),
      row("y", { branch: "detached at a41c9e2" })]) }) });
    const [x, y] = screen.getAllByRole("listitem");
    expect(x).toHaveTextContent("no activity recorded");
    expect(x!.querySelector("time")).toBeNull();
    expect(x).toHaveTextContent("branch unknown");
    expect(y).toHaveTextContent("detached at a41c9e2");
  });

  it("Resume names its row and calls onResume with that name; the meta line describes it", () => {
    const onResume = vi.fn(async () => true);
    view({ onResume });
    const button = screen.getByRole("button", { name: "Resume fixture-1" });
    expect(button).toHaveTextContent(/^Resume$/);
    expect(button).toHaveClass("fi-btn");
    const meta = document.getElementById(button.getAttribute("aria-describedby")!);
    expect(meta).toHaveTextContent("forge/fixture-1");
    fireEvent.click(button);
    expect(onResume).toHaveBeenCalledWith("fixture-1");
  });

  it("Start session calls onStart, and Enter in the name input submits it", async () => {
    const onStart = vi.fn();
    view({ onStart, name: "typed" });
    fireEvent.click(startButton());
    expect(onStart).toHaveBeenCalledTimes(1);
    await userEvent.type(screen.getByLabelText("Spawn name"), "{enter}");
    expect(onStart).toHaveBeenCalledTimes(2);
  });

  it("keeps the documented tab order: project, each Resume, the name, Start session", () => {
    view();
    const order = Array.from(document.querySelectorAll("select, button, input"))
      .map((el) => el.getAttribute("aria-label") ?? el.textContent);
    expect(order).toEqual(["Spawn project", "Resume fixture-1", "Resume api-spike", "Spawn name", "Start session"]);
  });
});

describe("SpawnForm: states and exact copy", () => {
  it("loading shows one busy line and no count; the new-session zone stays usable", () => {
    view({ dormant: query({ status: "pending", data: undefined }) });
    const line = screen.getByText("Looking for sessions that are not running…", { selector: "p.spawn-status" });
    expect(line).toHaveAttribute("aria-busy", "true");
    expect(within(resumeZone()).queryByText(/not running$/, { selector: ".spawn-count" })).toBeNull();
    expect(startButton()).toBeEnabled();
  });

  it("empty: says there is nothing to resume and points at the other choice", () => {
    view({ dormant: query({ data: listing([]) }) });
    expect(screen.getByText("Nothing to resume in fixture. Start a new one below.", { selector: "p.spawn-status" })).toBeVisible();
    expect(screen.getByText("Nothing to resume in fixture. Start a new one below.", { selector: "[aria-live]" })).toBeInTheDocument();
    expect(within(resumeZone()).queryByText(/not running$/, { selector: ".spawn-count" })).toBeNull();
    expect(document.activeElement).toBe(document.body);                                   // focus is not moved
  });

  it("error: an alert with the problem's detail and Try again, which refetches; Start stays enabled", () => {
    const refetch = vi.fn();
    view({ dormant: query({ status: "error", data: undefined, refetch,
      error: new ApiProblem(409, { code: "project_store_unavailable", detail: "The project list can't be read right now.",
        revision: null, current_object_key: null }) }) });
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Couldn't load this project's sessions. The project list can't be read right now.");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalledTimes(1);
    expect(startButton()).toBeEnabled();
  });

  it("error without a problem body still says what happened", () => {
    view({ dormant: query({ status: "error", data: undefined, error: new TypeError("Failed to fetch") }) });
    expect(screen.getByRole("alert")).toHaveTextContent("Couldn't load this project's sessions. The Command Center did not answer.");
  });

  it("tmux_unavailable from the list pauses resuming but not Start session", () => {
    view({ dormant: query({ data: listing([], { state: "tmux_unavailable",
      detail: "tmux could not be read, so it is not known which sessions are running." }) }) });
    expect(screen.getByText("Can't tell which sessions are running right now, so resuming is paused.", { selector: "p.spawn-status" }))
      .toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Resume / })).toBeNull();
    expect(startButton()).toBeEnabled();
  });

  it("a fleet without tmux disables every Resume AND Start session, with the same line as the reason", () => {
    view({ snapshot: snap({ tmux_state: "unavailable" }) });
    expect(screen.getByText("Can't tell which sessions are running right now, so resuming is paused.", { selector: "p.spawn-status" }))
      .toBeInTheDocument();
    for (const button of screen.getAllByRole("button", { name: /^Resume / })) expect(button).toBeDisabled();
    expect(startButton()).toBeDisabled();
  });

  it("layout_unreadable: an alert with the fixed detail and Try again; Start stays enabled", () => {
    const refetch = vi.fn();
    view({ dormant: query({ refetch, data: listing([], { state: "layout_unreadable", detail: "Its worktree list could not be read." }) }) });
    expect(screen.getByRole("alert")).toHaveTextContent("Can't read this project's worktrees: Its worktree list could not be read.");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalled();
    expect(startButton()).toBeEnabled();
  });

  it("an unlaunchable chosen project replaces both zones with a callout and a disabled Start session", () => {
    view({ snapshot: snap({ items: [project({ launchable: false, launch_blocker: "no .claude/forge-project.yml in /Users/me/fixture" })] }) });
    expect(screen.getByText("fixture can't start sessions: it has no .claude/forge-project.yml.")).toHaveClass("spawn-callout");
    expect(screen.queryByRole("region", { name: "Resume a session" })).toBeNull();
    expect(screen.queryByLabelText("Spawn name")).toBeNull();
    expect(startButton()).toBeDisabled();
    expect(screen.getByRole("option", { name: /^fixture/ })).toBeDisabled();
    expect(screen.getByRole("option", { name: /^fixture/ })).toHaveAttribute("title", "no .claude/forge-project.yml in /Users/me/fixture");
  });

  it("an unlaunchable answer from the list itself says so without a path", () => {
    view({ dormant: query({ data: listing([], { state: "unlaunchable", detail: "Its folder is missing." }) }) });
    expect(screen.getByText("fixture can't start sessions: its folder is missing.")).toBeInTheDocument();
  });

  it("names every unlaunchable project with its reason as visible text under the select", () => {
    view({ snapshot: snap({ items: [project(), project({ id: B, name: "broken", directory: "/b", launchable: false,
      launch_blocker: "no .claude/forge-project.yml in /b" }), project({ id: "p-cccccccccccc", name: "gone", directory: "/g",
      launchable: false, launch_blocker: "directory missing" })] }) });
    const line = screen.getByText(/^Can't start sessions in:/);
    expect(line).toBeVisible();
    expect(line).toHaveTextContent(
      "Can't start sessions in: broken (it has no .claude/forge-project.yml), gone (its folder is missing).");
    expect(line.textContent).not.toContain("/b");
  });

  it("read-only server: every Resume and Start session disabled, with one line saying why", () => {
    view({ snapshot: snap({ mutations_enabled: false }) });
    expect(screen.getByText("Starting sessions is turned off on this server.")).toBeInTheDocument();
    for (const button of screen.getAllByRole("button", { name: /^Resume / })) expect(button).toBeDisabled();
    expect(startButton()).toBeDisabled();
  });

  it("busy: everything disabled, and Resuming… only on the clicked row of the clicked project", () => {
    let release: (sent: boolean) => void = () => undefined;
    const onResume = vi.fn(() => new Promise<boolean>((resolve) => { release = resolve; }));
    const first = view({ onResume });
    fireEvent.click(screen.getByRole("button", { name: "Resume fixture-1" }));
    first.rerender(<SpawnForm {...props({ onResume, busy: true })} />);
    const rowOf = (name: string) => screen.getByRole("button", { name: `Resume ${name}` }).closest("li")!;
    expect(rowOf("fixture-1")).toHaveTextContent("Resuming…");
    expect(rowOf("api-spike")).not.toHaveTextContent("Resuming…");
    for (const button of screen.getAllByRole("button", { name: /^Resume / })) expect(button).toBeDisabled();
    expect(startButton()).toBeDisabled();
    expect(screen.getByText("Resuming fixture-1…", { selector: "[aria-live]" })).toBeInTheDocument();
    // The same name in ANOTHER project never shows the other project's progress.
    const other = snap({ items: [project(), project({ id: B, name: "other", directory: "/o" })] });
    first.rerender(<SpawnForm {...props({ onResume, busy: true, snapshot: other, projectId: B,
      dormant: query({ data: listing([row("fixture-1")], { project_id: B }) }) })} />);
    expect(screen.getByRole("button", { name: "Resume fixture-1" }).closest("li")).not.toHaveTextContent("Resuming…");
    act(() => release(true));
  });

  it("Resuming… clears when the launch is no longer pending, and when nothing was sent", async () => {
    let release: (sent: boolean) => void = () => undefined;
    const onResume = vi.fn(() => new Promise<boolean>((resolve) => { release = resolve; }));
    const first = view({ onResume });
    fireEvent.click(screen.getByRole("button", { name: "Resume fixture-1" }));
    expect(screen.getByRole("button", { name: "Resume fixture-1" }).closest("li")).toHaveTextContent("Resuming…");
    await act(async () => release(false));
    expect(screen.getByRole("button", { name: "Resume fixture-1" }).closest("li")).not.toHaveTextContent("Resuming…");
    fireEvent.click(screen.getByRole("button", { name: "Resume fixture-1" }));
    first.rerender(<SpawnForm {...props({ onResume, busy: true })} />);
    await act(async () => release(true));
    first.rerender(<SpawnForm {...props({ onResume, busy: false })} />);
    expect(screen.getByRole("button", { name: "Resume fixture-1" }).closest("li")).not.toHaveTextContent("Resuming…");
    expect(screen.getByRole("button", { name: "Resume fixture-1" })).toBeEnabled();
  });

  it("a not_resumable row keeps branch AND last activity, shows its reason, and offers no Resume", () => {
    view({ dormant: query({ data: listing([
      row("spike", { status: "not_resumable", reason: "name_in_use", branch: "feat/spike" }),
      row("hand-made", { status: "not_resumable", reason: "outside_layout" }),
      row("v1.2", { status: "not_resumable", reason: "unsupported_name", last_activity: null }),
    ]) }) });
    const [spike, hand, dotted] = screen.getAllByRole("listitem");
    expect(spike).toHaveTextContent("feat/spike");
    expect(spike!.querySelector("time")).toHaveTextContent("2h ago");
    expect(spike).toHaveTextContent("A running session is already named spike.");
    expect(spike).toHaveTextContent("Can't resume");
    expect(spike).toHaveAttribute("data-status", "not_resumable");
    expect(hand).toHaveTextContent("Made outside this project's current worktree settings, so it can't be resumed from here.");
    expect(dotted).toHaveTextContent("Its name has characters the Command Center can't start.");
    expect(screen.queryByRole("button", { name: /^Resume / })).toBeNull();
    const cant = within(spike!).getByText("Can't resume");
    const described = cant.getAttribute("aria-describedby")!.split(" ").map((id) => document.getElementById(id)?.textContent);
    expect(described.join(" ")).toContain("feat/spike");
    expect(described.join(" ")).toContain("A running session is already named spike.");
  });

  it("a typed name equal to a listed dormant name says it resumes; the button keeps its name", () => {
    view({ name: "fixture-1" });
    expect(screen.getByText("fixture-1 is not running; this resumes it.")).toBeInTheDocument();
    expect(startButton()).toHaveTextContent(/^Start session$/);
  });

  it("shows the stale-resume notice and the resume-fell-back notice", () => {
    view({ resumeNotice: "fixture-1 can no longer be resumed. The list has been refreshed.",
      receiptNotice: "fixture-1 could not be resumed, so a new session was started under that name." });
    expect(screen.getByText("fixture-1 can no longer be resumed. The list has been refreshed.")).toBeInTheDocument();
    expect(screen.getByText("fixture-1 could not be resumed, so a new session was started under that name.")).toBeInTheDocument();
  });

  it("an answer for another project is never rendered for the chosen one", () => {
    view({ dormant: query({ data: listing([row("stale-row")], { project_id: B }) }) });
    expect(screen.queryByRole("button", { name: "Resume stale-row" })).toBeNull();
    expect(screen.getByText("Looking for sessions that are not running…", { selector: "p.spawn-status" })).toBeInTheDocument();
  });

  it("no projects: the existing copy, the name input as today and a disabled Start session, no select", () => {
    view({ snapshot: snap({ items: [] }), projectId: "" });
    expect(screen.getByText("Add a project first.")).toBeInTheDocument();
    expect(startButton()).toBeDisabled();
    expect(screen.queryByLabelText("Spawn project")).toBeNull();
    expect(screen.getByLabelText("Spawn name")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Resume a session" })).toBeNull();
  });
});

// cc-start-name-error: "My Project - Headless" used to fail with no word at all.
describe("SpawnForm: the session-name rule", () => {
  it.each([["", true], ["My-Project-Headless", true], ["_x", true], ["a".repeat(64), true],
    ["My Project - Headless", false], ["a.b", false], ["-x", false], ["a".repeat(65), false]])(
    "nameValid(%j) is %s", (name, ok) => { expect(nameValid(name)).toBe(ok); });

  it.each([["My Project - Headless", "My-Project-Headless"], ["  my session.v2  ", "my-session-v2"],
    ["--x--", "x"], ["a  b", "a-b"], ["...", ""], ["b".repeat(70), "b".repeat(64)]])(
    "suggestName(%j) is %j", (name, suggestion) => { expect(suggestName(name)).toBe(suggestion); });

  it("an invalid name shows the rule under the field, disables Start and sends nothing", () => {
    const onStart = vi.fn();
    view({ name: "My Project - Headless", onStart });
    const input = screen.getByLabelText("Spawn name");
    expect(input).toHaveAttribute("aria-invalid", "true");
    const rule = screen.getByText(NAME_RULE);
    expect(input).toHaveAttribute("aria-describedby", rule.id);
    expect(startButton()).toBeDisabled();
    fireEvent.submit(startButton().closest("form")!);
    expect(onStart).not.toHaveBeenCalled();
  });

  it("Use <suggestion> fills the field on click, and only on click", () => {
    const onName = vi.fn();
    view({ name: "My Project - Headless", onName });
    expect(onName).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Use My-Project-Headless" }));
    expect(onName).toHaveBeenCalledWith("My-Project-Headless");
  });

  it("offers no Use button when nothing usable is left, and no rule for a valid name", () => {
    const { unmount } = view({ name: "..." });
    expect(screen.getByText(NAME_RULE)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Use / })).toBeNull();
    unmount();
    view({ name: "My-Project-Headless" });
    expect(screen.queryByText(NAME_RULE)).toBeNull();
    expect(screen.getByLabelText("Spawn name")).not.toHaveAttribute("aria-invalid");
    expect(startButton()).toBeEnabled();
  });

  it("a start error is an alert directly under Start session", () => {
    view({ dormant: query({ data: listing([]) }), error: "The server refused the request (HTTP 422)." });
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("The server refused the request (HTTP 422).");
    expect(alert).toHaveClass("spawn-error");
    expect(startButton().nextElementSibling).toBe(alert);
  });
});

describe("blockerReason", () => {
  it.each([
    ["directory missing", "its folder is missing"],
    ["no longer a Git repository", "it is no longer a Git repository"],
    ["no .claude/forge-project.yml in /x/y", "it has no .claude/forge-project.yml"],
    ["anything else", "it can't be started right now"],
  ])("%s", (blocker, reason) => {
    expect(blockerReason(blocker)).toBe(reason);
  });
});
