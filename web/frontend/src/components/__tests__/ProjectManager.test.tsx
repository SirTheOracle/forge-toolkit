import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ProjectManager from "../ProjectManager";
import * as api from "../../api";
import { makeCard, makeFleet } from "../../test-fixtures";
import type { DirectoryListing, FleetSnapshot, ProjectView } from "../../types";

vi.mock("../../api", async () => {
  const actual = await vi.importActual<typeof api>("../../api");
  return { ...actual, createProject: vi.fn(), updateProject: vi.fn(), deleteProject: vi.fn(), assignSession: vi.fn(),
    clearAssignment: vi.fn(), listDirectory: vi.fn() };
});

const A = "p-aaaaaaaaaaaa";
const B = "p-bbbbbbbbbbbb";
const project = (id: string, name: string, members: [string, "manual" | "repo"][] = []): ProjectView => ({ id, name,
  directory: `/${name}`, origin: "user", launchable: true, launch_blocker: "",
  members: members.map(([session_key, source]) => ({ session_key, location: "root" as const, source })) });
function fleet(over: Partial<FleetSnapshot> = {}): FleetSnapshot {
  return makeFleet([makeCard("forgeB"), makeCard("forgetoolkit"), makeCard("animate")], {
    projects: { state: "ok", detail: "", items: [project(A, "forge-toolkit", [["forgeB", "repo"], ["forgetoolkit", "manual"]]),
      project(B, "headless_factory", [["animate", "repo"]])], unassigned: [] }, ...over });
}
const listing = (path: string, in_git = true): DirectoryListing => ({ path, parent: "/", in_git, repo_toplevel: in_git ? path : null,
  project: null, entries: [], truncated: false, skipped: 0, shortcuts: [] });
function open(props: Partial<Parameters<typeof ProjectManager>[0]> = {}) {
  const all = { fleet: fleet(), open: { projectId: A }, onClose: vi.fn(), onChanged: vi.fn(), ...props };
  render(<ProjectManager {...all} />);
  return all;
}
const dialog = () => screen.getByRole("dialog", { name: "Manage projects" });

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.listDirectory).mockImplementation(async (path) => listing(path ?? "/home"));
});

describe("ProjectManager", () => {
  it("opens over the workspace on the requested project with its counts, fields and assignments", () => {
    open();
    expect(dialog()).toHaveAttribute("open");
    const list = within(screen.getByRole("navigation", { name: "Saved projects" }));
    expect(list.getByRole("button", { name: /^forge-toolkit/ })).toHaveAttribute("aria-pressed", "true");
    expect(list.getByRole("button", { name: /^forge-toolkit/ })).toHaveTextContent(/2$/);
    expect(list.getByRole("button", { name: /^forge-toolkit/ })).toHaveFocus();
    expect(screen.getByRole("heading", { name: "Project details" })).toBeInTheDocument();
    expect(screen.getByLabelText("Project name")).toHaveValue("forge-toolkit");
    expect(screen.getByLabelText("Project name")).toHaveAttribute("maxLength", "80");                   // D11
    expect(document.querySelector(".fi-folder-path")).toHaveTextContent("/forge-toolkit");
    expect(screen.queryByRole("group", { name: "Folder browser" })).toBeNull();                      // collapsed until asked
    const assignments = within(screen.getByRole("region", { name: "Session assignments" }));
    expect(assignments.getByRole("heading")).toHaveTextContent("Session assignments 2");
    expect(assignments.getByText("Matched by repository")).toBeInTheDocument();
    expect(assignments.getByText("Manual")).toBeInTheDocument();
    expect(assignments.getAllByRole("button", { name: "Use repo match" })).toHaveLength(1);
    expect(assignments.getByRole("option", { name: "animate · headless_factory" })).toBeInTheDocument();
    expect(assignments.getByRole("button", { name: "Assign session" })).toBeDisabled();
  });

  it("creates through the shared editor and the server folder browser, then selects the saved project", async () => {
    vi.mocked(api.createProject).mockResolvedValue(project("p-cccccccccccc", "fixture"));
    const props = open({ open: { projectId: null } });
    expect(screen.getByRole("heading", { name: "Add project" })).toBeInTheDocument();
    expect(screen.getByLabelText("Project name")).toHaveFocus();
    expect(screen.getByRole("button", { name: "Create project" })).toBeDisabled();
    fireEvent.click(await screen.findByRole("button", { name: "Use this folder" }));
    expect(document.querySelector(".fi-folder-path")).toHaveTextContent("/home");
    expect(screen.getByLabelText("Project name")).toHaveValue("home");                            // default from the folder
    fireEvent.change(screen.getByLabelText("Project name"), { target: { value: "fixture" } });
    fireEvent.keyDown(screen.getByLabelText("Project name"), { key: "Enter" });                  // Enter saves (mock)
    await waitFor(() => expect(api.createProject).toHaveBeenCalledWith({ name: "fixture", directory: "/home" }));
    expect(await screen.findByText("Project created.")).toBeInTheDocument();
    expect(props.onChanged).toHaveBeenCalled();
    expect(screen.getByRole("heading", { name: "Project details" })).toBeInTheDocument();
  });

  it("saves a rename and a new folder under the same id, and keeps the edits on a refusal", async () => {
    vi.mocked(api.updateProject).mockRejectedValueOnce(new api.ApiProblem(409, { code: "name_taken", detail: "a project named headless_factory already exists", revision: null, current_object_key: null }));
    open();
    fireEvent.change(screen.getByLabelText("Project name"), { target: { value: "headless_factory" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("name_taken: a project named headless_factory already exists");
    expect(screen.getByLabelText("Project name")).toHaveValue("headless_factory");
    vi.mocked(api.updateProject).mockResolvedValueOnce(project(A, "toolkit"));
    fireEvent.change(screen.getByLabelText("Project name"), { target: { value: "toolkit" } });
    fireEvent.click(screen.getByRole("button", { name: "Change folder" }));
    fireEvent.click(await screen.findByRole("button", { name: "Use this folder" }));
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(api.updateProject).toHaveBeenLastCalledWith(A, { name: "toolkit", directory: "/forge-toolkit" }));
    expect(await screen.findByText("Project changes saved.")).toBeInTheDocument();
  });

  it("assigns a session that belongs elsewhere and restores a manual one to its repository match", async () => {
    vi.mocked(api.assignSession).mockResolvedValue(undefined);
    vi.mocked(api.clearAssignment).mockResolvedValue(undefined);
    const props = open();
    fireEvent.change(screen.getByLabelText("Session to assign"), { target: { value: "animate" } });
    fireEvent.click(screen.getByRole("button", { name: "Assign session" }));
    await waitFor(() => expect(api.assignSession).toHaveBeenCalledWith("animate", A));
    expect(await screen.findByText("animate assigned to forge-toolkit.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Use repo match" }));
    await waitFor(() => expect(api.clearAssignment).toHaveBeenCalledWith("forgetoolkit"));
    expect(await screen.findByText("forgetoolkit now uses its repository match.")).toBeInTheDocument();
    expect(props.onChanged).toHaveBeenCalledTimes(2);
  });

  it("removes a project only after a confirmation that names it and says where its sessions go", async () => {
    vi.mocked(api.deleteProject).mockResolvedValue(undefined);
    open();
    fireEvent.click(screen.getByRole("button", { name: "Remove project" }));
    expect(screen.getByText(/Sessions it matched by repository move to No project/)).toHaveTextContent("Remove forge-toolkit from Command Center?");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(api.deleteProject).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Remove project" }));
    fireEvent.click(within(dialog().querySelector("footer")!).getAllByRole("button", { name: "Remove project" }).at(-1)!);
    await waitFor(() => expect(api.deleteProject).toHaveBeenCalledWith(A));
    expect(await screen.findByText("forge-toolkit removed.")).toBeInTheDocument();
  });

  it("explains a read-only server and disables every write", () => {
    open({ fleet: fleet({ mutations_enabled: false, mutations_detail: "launcher disabled mutations" }) });
    expect(screen.getByText("Read-only: launcher disabled mutations")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Remove project" })).toBeDisabled();
  });

  it("closes from its close button and Escape", () => {
    const props = open();
    fireEvent.click(screen.getByRole("button", { name: "Close Manage projects" }));
    expect(props.onClose).toHaveBeenCalledTimes(1);
    fireEvent(dialog(), new Event("cancel", { cancelable: true }));
    expect(props.onClose).toHaveBeenCalledTimes(2);
  });
});
