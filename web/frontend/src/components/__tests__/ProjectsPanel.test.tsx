import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ProjectsPanel from "../ProjectsPanel";
import * as api from "../../api";
import { makeCard, makeFleet } from "../../test-fixtures";
import type { FleetSnapshot, ProjectView } from "../../types";

vi.mock("../../api", async () => {
  const actual = await vi.importActual<typeof api>("../../api");
  return { ...actual, createProject: vi.fn(), deleteProject: vi.fn(), listDirectory: vi.fn() };
});

const project = (over: Partial<ProjectView> = {}): ProjectView => ({ id: "p-aaaaaaaaaaaa", name: "forge-toolkit",
  directory: "/r/forge-toolkit", origin: "seed", members: [], launchable: true, launch_blocker: "", ...over });

function grouped(): FleetSnapshot {
  const a = makeCard("forgeB", { identity: { ...makeCard("forgeB").identity, root: "/r/forge-toolkit/.forge-worktrees/forge-toolkit-forgeB" } });
  const b = makeCard("goparent", { status: "idle", identity: { ...makeCard("goparent").identity, root: "/r/goparent" } });
  const c = makeCard("scratch", { identity: { ...makeCard("scratch").identity, root: "/tmp/scratch" } });
  const d = makeCard("loose", { identity: { ...makeCard("loose").identity, root: "/r/loose/.forge-worktrees/loose-x" } });
  return makeFleet([a, b, c, d], { projects: { state: "ok", detail: "", items: [
    project({ members: [{ session_key: "forgeB", location: "worktree" }] }),
    project({ id: "p-bbbbbbbbbbbb", name: "goparent", directory: "/r/goparent", members: [{ session_key: "goparent", location: "root" }] }),
    project({ id: "p-cccccccccccc", name: "idle-one", directory: "/r/idle-one" }),
    project({ id: "p-dddddddddddd", name: "blocked", directory: "/r/blocked", launchable: false, launch_blocker: "no .claude/forge-project.yml in /r/blocked" }),
  ], unassigned: [
    { session_key: "scratch", in_git: false, suggested_name: null, suggested_directory: null },
    { session_key: "loose", in_git: true, suggested_name: "loose", suggested_directory: "/r/loose" },
  ] } });
}

function show(fleet: FleetSnapshot | null = grouped(), over: Partial<Parameters<typeof ProjectsPanel>[0]> = {}) {
  const props = { fleet, selected: null, onSelect: vi.fn(), onStartIn: vi.fn(), onChanged: vi.fn(), ...over };
  render(<ProjectsPanel {...props} />);
  return props;
}

beforeEach(() => {
  vi.mocked(api.createProject).mockReset();
  vi.mocked(api.deleteProject).mockReset();
  vi.mocked(api.listDirectory).mockReset();
  vi.mocked(api.listDirectory).mockResolvedValue({ path: "/r/loose", parent: "/r", in_git: true, repo_toplevel: "/r/loose",
    project: null, entries: [], truncated: false, skipped: 0, shortcuts: [] });
});

describe("ProjectsPanel", () => {
  it("groups sessions under their project with project root / worktree tags, and selects on click", () => {
    const props = show();
    const ft = screen.getByRole("group", { name: "Project forge-toolkit" });
    const member = within(ft).getByRole("button", { name: /^Open forgeB/ });
    expect(member).toHaveTextContent("forgeB · forge-toolkit-forgeB · worktree · working");
    expect(member).toHaveAttribute("title", "/r/forge-toolkit/.forge-worktrees/forge-toolkit-forgeB");
    expect(within(screen.getByRole("group", { name: "Project goparent" })).getByRole("button", { name: /^Open goparent/ }))
      .toHaveTextContent("project root · idle");
    fireEvent.click(member);
    expect(props.onSelect).toHaveBeenCalledWith("forgeB");
  });

  it("lists a project with zero sessions, with its directory in the title", () => {
    show();
    const idle = screen.getByRole("group", { name: "Project idle-one" });
    expect(within(idle).getByText("No live sessions")).toBeInTheDocument();
    expect(within(idle).getByText("idle-one", { selector: ".project-dir" })).toHaveAttribute("title", "/r/idle-one");
  });

  it("renders with no sessions and no projects", () => {
    show(makeFleet([]));
    expect(screen.getByRole("region", { name: "Projects" })).toBeInTheDocument();
    expect(screen.getByText("Add project")).toBeInTheDocument();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("says so when the store is unavailable or not seeded yet", () => {
    show(makeFleet([], { projects: { state: "unavailable", detail: "projects file is not valid JSON", items: [], unassigned: [] } }));
    expect(screen.getByRole("status")).toHaveTextContent("Projects are unavailable: projects file is not valid JSON");
  });

  it("Start session hands the project to the launch form; a blocked project cannot start", () => {
    const props = show();
    fireEvent.click(screen.getByRole("button", { name: "Start session in forge-toolkit" }));
    expect(props.onStartIn).toHaveBeenCalledWith("p-aaaaaaaaaaaa");
    const blocked = screen.getByRole("button", { name: "Start session in blocked" });
    expect(blocked).toBeDisabled();
    expect(blocked).toHaveAttribute("title", "no .claude/forge-project.yml in /r/blocked");
  });

  it("delete asks first, with the copy that says nothing on disk changes, then removes the entry only", async () => {
    vi.mocked(api.deleteProject).mockResolvedValue(undefined);
    const props = show();
    fireEvent.click(screen.getByRole("button", { name: "Delete project forge-toolkit" }));
    expect(screen.getByText("Removes it from the Command Center only. Its folder, worktrees and 1 running session are left as they are.")).toBeInTheDocument();
    expect(api.deleteProject).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm delete forge-toolkit" }));
    await waitFor(() => expect(api.deleteProject).toHaveBeenCalledWith("p-aaaaaaaaaaaa"));
    await waitFor(() => expect(props.onChanged).toHaveBeenCalled());
  });

  it("No project offers Save as project for a git session and explains a non-git one", async () => {
    show();
    const none = screen.getByRole("group", { name: "No project" });
    expect(within(none).getByText("Not in a Git repository — cannot be a project.")).toBeInTheDocument();
    fireEvent.click(within(none).getByRole("button", { name: "Save loose as project" }));
    expect(await screen.findByLabelText("Project name")).toHaveValue("loose");
    expect(screen.getByText("/r/loose", { selector: ".project-chosen code" })).toBeInTheDocument();
    await waitFor(() => expect(api.listDirectory).toHaveBeenCalledWith("/r/loose", false));
  });

  it("saves a project chosen in the picker and shows a refusal", async () => {
    vi.mocked(api.createProject).mockRejectedValueOnce(new api.ApiProblem(409, { code: "name_taken", detail: "a project named loose already exists", revision: null, current_object_key: null }));
    vi.mocked(api.createProject).mockResolvedValueOnce(project({ id: "p-eeeeeeeeeeee", name: "loose-2", directory: "/r/loose" }));
    const props = show();
    fireEvent.click(screen.getByRole("button", { name: "Save loose as project" }));
    fireEvent.click(await screen.findByRole("button", { name: "Use this folder" }));
    fireEvent.click(screen.getByRole("button", { name: "Save project" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("name_taken: a project named loose already exists");
    fireEvent.change(screen.getByLabelText("Project name"), { target: { value: "loose-2" } });
    fireEvent.click(screen.getByRole("button", { name: "Save project" }));
    await waitFor(() => expect(api.createProject).toHaveBeenLastCalledWith({ name: "loose-2", directory: "/r/loose" }));
    await waitFor(() => expect(props.onChanged).toHaveBeenCalled());
  });

  it("read-only mode disables every write", () => {
    show({ ...grouped(), mutations_enabled: false });
    expect(screen.getByRole("button", { name: "Start session in forge-toolkit" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Delete project forge-toolkit" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Save loose as project" })).toBeDisabled();
  });
});
