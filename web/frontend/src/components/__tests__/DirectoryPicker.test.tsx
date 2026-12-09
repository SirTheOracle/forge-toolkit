import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import DirectoryPicker, { NOT_GIT_TEXT } from "../DirectoryPicker";
import * as api from "../../api";
import type { DirectoryListing } from "../../types";

vi.mock("../../api", async () => {
  const actual = await vi.importActual<typeof api>("../../api");
  return { ...actual, listDirectory: vi.fn() };
});

const entry = (name: string, parent: string, over: Partial<DirectoryListing["entries"][number]> = {}) =>
  ({ name, path: `${parent}/${name}`, is_git: false, is_symlink: false, ...over });

const TREE: Record<string, DirectoryListing> = {
  "/home": { path: "/home", parent: "/", in_git: false, repo_toplevel: null, project: null, truncated: false, skipped: 0,
    entries: [entry("code", "/home"), entry(".cache", "/home")].filter((e) => !e.name.startsWith(".")),
    shortcuts: [{ name: "Home", directory: "/home" }, { name: "forge-toolkit", directory: "/home/code/forge-toolkit" }] },
  "/home/code": { path: "/home/code", parent: "/home", in_git: false, repo_toplevel: null, project: null, truncated: false,
    skipped: 0, entries: [entry("forge-toolkit", "/home/code", { is_git: true }), entry("notes", "/home/code"),
      entry("linked", "/home/code", { is_symlink: true }), entry("saved", "/home/code", { is_git: true })], shortcuts: [] },
  "/home/code/forge-toolkit": { path: "/home/code/forge-toolkit", parent: "/home/code", in_git: true,
    repo_toplevel: "/home/code/forge-toolkit", project: null, truncated: false, skipped: 0, entries: [], shortcuts: [] },
  "/home/code/notes": { path: "/home/code/notes", parent: "/home/code", in_git: false, repo_toplevel: null, project: null,
    truncated: true, skipped: 0, entries: [], shortcuts: [] },
  "/home/code/saved": { path: "/home/code/saved", parent: "/home/code", in_git: true, repo_toplevel: "/home/code/saved",
    project: { id: "p-aaaaaaaaaaaa", name: "Saved" }, truncated: false, skipped: 0, entries: [], shortcuts: [] },
};

beforeEach(() => {
  vi.mocked(api.listDirectory).mockReset();
  vi.mocked(api.listDirectory).mockImplementation(async (path, hidden) => {
    const key = path ?? "/home";
    if (key === "/home" && hidden) return { ...TREE["/home"]!, entries: [entry(".cache", "/home"), entry("code", "/home")] };
    const found = TREE[key];
    if (!found) throw new api.ApiProblem(403, { code: "directory_unreadable", detail: `${key} cannot be listed`, revision: null, current_object_key: null });
    return found;
  });
});

async function into(name: string | RegExp) {
  fireEvent.click(await screen.findByRole("button", { name }));
}

describe("DirectoryPicker", () => {
  it("the edited project's own repository can be chosen (allowProject); another project's cannot", async () => {
    const onChoose = vi.fn();
    const { unmount } = render(<DirectoryPicker initialPath="/home/code/saved" allowProject="p-aaaaaaaaaaaa" onChoose={onChoose} />);
    await screen.findByText("/home/code/saved");
    expect(screen.queryByText(/Already in project/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Use this folder" }));
    expect(onChoose).toHaveBeenCalledWith("/home/code/saved", "saved");
    unmount();
    render(<DirectoryPicker initialPath="/home/code/saved" allowProject="p-bbbbbbbbbbbb" onChoose={vi.fn()} />);
    await screen.findByText("Already in project Saved.");
    expect(screen.getByRole("button", { name: "Use this folder" })).toBeDisabled();
  });
  it("navigates into a folder and back up by clicks only, and tags git folders and links", async () => {
    render(<DirectoryPicker onChoose={vi.fn()} />);
    await screen.findByText("/home");
    await into(/^code/);
    await screen.findByText("/home/code");
    expect(screen.getByRole("button", { name: /^forge-toolkit/ })).toHaveTextContent("Git");
    expect(screen.getByRole("button", { name: /^linked/ })).toHaveTextContent("link");
    expect(screen.getByRole("button", { name: /^notes/ })).not.toHaveTextContent("Git");
    fireEvent.click(screen.getByRole("button", { name: "Up" }));
    await screen.findByText("/home");
    expect(screen.getByRole("textbox", { name: "Go to folder" })).toHaveValue("");    // never typed
  });

  it("chooses a git folder: fills the directory and a default name", async () => {
    const onChoose = vi.fn();
    render(<DirectoryPicker onChoose={onChoose} />);
    await screen.findByText("/home");
    await into(/^code/);
    await screen.findByText("/home/code");
    await into(/^forge-toolkit/);
    await screen.findByText("/home/code/forge-toolkit");
    fireEvent.click(screen.getByRole("button", { name: "Use this folder" }));
    expect(onChoose).toHaveBeenCalledWith("/home/code/forge-toolkit", "forge-toolkit");
  });

  it("a non-git folder disables Use this folder and says to create the repository first (C10)", async () => {
    render(<DirectoryPicker onChoose={vi.fn()} />);
    await screen.findByText("/home");
    await into(/^code/);
    await screen.findByText("/home/code");
    await into(/^notes/);
    await screen.findByText("/home/code/notes");
    expect(screen.getByRole("button", { name: "Use this folder" })).toBeDisabled();
    expect(screen.getByText(NOT_GIT_TEXT)).toBeInTheDocument();
    expect(NOT_GIT_TEXT).toContain("Create one first (`git init`, then make a first commit)");
    expect(screen.getByText("Showing the first 500 folders.")).toBeInTheDocument();
  });

  it("a repository that already has a project cannot be chosen again", async () => {
    render(<DirectoryPicker onChoose={vi.fn()} />);
    await screen.findByText("/home");
    await into(/^code/);
    await screen.findByText("/home/code");
    await into(/^saved/);
    await screen.findByText("Already in project Saved.");
    expect(screen.getByRole("button", { name: "Use this folder" })).toBeDisabled();
  });

  it("the hidden toggle asks the server for dot-folders", async () => {
    render(<DirectoryPicker onChoose={vi.fn()} />);
    await screen.findByText("/home");
    expect(screen.queryByRole("button", { name: ".cache" })).toBeNull();
    fireEvent.click(screen.getByLabelText("Show hidden folders"));
    await screen.findByRole("button", { name: ".cache" });
    expect(vi.mocked(api.listDirectory)).toHaveBeenLastCalledWith("/home", true);
  });

  it("an error shows the detail and stays on the previous folder", async () => {
    render(<DirectoryPicker onChoose={vi.fn()} />);
    await screen.findByText("/home");
    fireEvent.change(screen.getByRole("textbox", { name: "Go to folder" }), { target: { value: "/private" } });
    fireEvent.click(screen.getByRole("button", { name: "Go" }));
    await screen.findByText("/private cannot be listed");
    expect(screen.getByText("/home")).toBeInTheDocument();
  });

  it("shortcuts open their folder", async () => {
    render(<DirectoryPicker onChoose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "forge-toolkit" }));
    await waitFor(() => expect(vi.mocked(api.listDirectory)).toHaveBeenLastCalledWith("/home/code/forge-toolkit", false));
  });
});
