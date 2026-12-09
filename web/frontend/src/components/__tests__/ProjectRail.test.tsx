import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import ProjectRail from "../ProjectRail";
import ProjectPicker from "../ProjectPicker";
import { makeCard, makeFleet } from "../../test-fixtures";
import type { FleetSnapshot, ProjectView } from "../../types";
import { NO_PROJECT, UNASSIGNED_TESTS } from "../../scope";

const project = (id: string, name: string, members: string[] = []): ProjectView => ({ id, name, directory: `/${name}`, origin: "user",
  members: members.map((session_key) => ({ session_key, location: "root" as const })), launchable: true, launch_blocker: "" });
function fleet(): FleetSnapshot {
  const t = makeCard("t");
  const o = makeCard("o");
  return makeFleet([makeCard("a"), makeCard("b"), { ...t, identity: { ...t.identity, ephemeral: true } },
    { ...o, identity: { ...o.identity, ephemeral: true } }, makeCard("loose")],
  { projects: { state: "ok", detail: "", items: [project("p-a", "forge-toolkit", ["a", "b", "t"]), project("p-z", "zero")], unassigned: [] } });
}
const rail = (over: Partial<Parameters<typeof ProjectRail>[0]> = {}) => {
  const props = { fleet: fleet(), scope: null, tests: new Set<string>(), onOnly: vi.fn(), onTests: vi.fn(), onManage: vi.fn(), onAdd: vi.fn(), ...over };
  render(<ProjectRail {...props} />);
  return props;
};

describe("ProjectRail", () => {
  it("lists every saved project with its regular count, its tests separately, No project, and the management actions", () => {
    rail();
    expect(screen.getByRole("button", { name: "All projects 2" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Show only forge-toolkit" })).toHaveTextContent(/forge-toolkit2$/);
    expect(screen.getByRole("button", { name: "Show only zero" })).toHaveTextContent(/zero0$/);
    expect(screen.getByRole("button", { name: "Test sessions (1)" })).toHaveAttribute("aria-controls", "forge-session-list");
    expect(screen.getByRole("button", { name: "Show only sessions with no project" })).toHaveTextContent(/1$/);
    expect(screen.getByRole("button", { name: "Unassigned test sessions (1)" })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /test sessions/i })).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Manage projects" })).toHaveAttribute("aria-haspopup", "dialog");
    expect(screen.queryByText("/forge-toolkit")).toBeNull();                                   // no worktree strings
  });

  it("scopes, discloses and opens the manager from its entry point", () => {
    const props = rail({ tests: new Set(["p-a"]) });
    fireEvent.click(screen.getByRole("button", { name: "Show only zero" }));
    expect(props.onOnly).toHaveBeenCalledWith("p-z");
    fireEvent.click(screen.getByRole("button", { name: "Show only sessions with no project" }));
    expect(props.onOnly).toHaveBeenCalledWith(NO_PROJECT);
    expect(screen.getByRole("button", { name: "Test sessions (1)" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Unassigned test sessions (1)" }));
    expect(props.onTests).toHaveBeenCalledWith(UNASSIGNED_TESTS);
    fireEvent.click(screen.getByRole("button", { name: "Add project" }));
    expect(props.onAdd).toHaveBeenCalledWith(screen.getByRole("button", { name: "Add project" }));
  });

  it("marks a single scoped project pressed and leaves No project out of a project subset", () => {
    rail({ scope: ["p-a"] });
    expect(screen.getByRole("button", { name: "Show only forge-toolkit" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "All projects 2" })).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByRole("button", { name: "Show only sessions with no project" })).toBeNull();
  });

  it("says when the store is unavailable and still offers the actions", () => {
    const f = fleet();
    rail({ fleet: { ...f, projects: { ...f.projects, state: "unavailable", detail: "bad json", items: [] } } });
    expect(screen.getByRole("status")).toHaveTextContent("Projects are unavailable: bad json");
    expect(screen.getByRole("button", { name: "Add project" })).toBeEnabled();
  });
});

describe("ProjectPicker", () => {
  const items = fleet().projects.items;
  it("shows one All projects control with the count when everything is selected, chips for a subset", () => {
    const { rerender } = render(<ProjectPicker projects={items} scope={null} onToggle={vi.fn()} onAll={vi.fn()} />);
    expect(screen.getByRole("button", { name: "All projects 2" })).toHaveAttribute("aria-expanded", "false");
    expect(document.querySelector(".fi-chips")).toBeNull();
    rerender(<ProjectPicker projects={items} scope={["p-a"]} onToggle={vi.fn()} onAll={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Projects" })).toBeInTheDocument();
    expect(document.querySelector(".fi-chips")).toHaveTextContent("forge-toolkit");
    expect(document.querySelector(".fi-chips .fi-chip")).toHaveClass("fi-blue");
  });

  it("opens a native checkbox list, keeps the last box checked, and closes on Escape and outside clicks", () => {
    const onToggle = vi.fn();
    const onAll = vi.fn();
    render(<><ProjectPicker projects={items} scope={["p-a"]} onToggle={onToggle} onAll={onAll} /><p>outside</p></>);
    const button = screen.getByRole("button", { name: "Projects" });
    fireEvent.click(button, { detail: 0 });                                              // keyboard activation
    const options = screen.getByRole("group", { name: "Visible projects" });
    expect(button).toHaveAttribute("aria-expanded", "true");
    expect(within(options).getByRole("button", { name: /All projects/ })).toHaveFocus();
    expect(within(options).getByRole("checkbox", { name: "forge-toolkit" })).toBeDisabled();
    fireEvent.click(within(options).getByRole("checkbox", { name: "zero" }));
    expect(onToggle).toHaveBeenCalledWith("p-z", true);
    fireEvent.keyDown(within(options).getByRole("checkbox", { name: "zero" }), { key: "Escape" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(button).toHaveFocus();
    fireEvent.click(button, { detail: 1 });
    fireEvent.click(screen.getByText("outside"));
    expect(button).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(button, { detail: 1 });
    fireEvent.click(within(screen.getByRole("group", { name: "Visible projects" })).getByRole("button", { name: /All projects/ }));
    expect(onAll).toHaveBeenCalled();
  });
});
