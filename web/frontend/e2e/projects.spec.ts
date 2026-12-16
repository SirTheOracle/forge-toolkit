import { test, expect } from "@playwright/test";
import { existsSync, readFileSync, realpathSync } from "node:fs";
import { resolve } from "node:path";
import { FIXTURE, addFixtureProject, alterFixture, resetEmptyFixture } from "./helpers";

// command-center-project-sessions, end to end against the disposable fixture (never real Forge):
// C8 browse-and-pick, C10 non-git refusal, C1 zero-session project, C3 two starts -> two
// worktrees, C11 typed-name resume and the running-name refusal, C4 removal leaves everything.
// command-center-project-inbox: through the rail, the Manage projects dialog and New session.
test.beforeEach(resetEmptyFixture);

type FixtureSession = { name: string; root: string };
const sessions = (): FixtureSession[] => JSON.parse(readFileSync(resolve(FIXTURE, "fixture-state.json"), "utf8")).sessions;
const badge = (page: import("@playwright/test").Page, name: string) =>
  page.getByRole("button", { name: new RegExp(`^${name} · `) }).locator(".row-project");

test("a project is browsed to, started twice, resumed by name and removed without touching its sessions", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/");
  // An empty fleet opens the launch form in the New session popover; it needs a project.
  const launch = page.getByRole("dialog", { name: "Start a new session" });
  await expect(launch.getByText("Add a project first.")).toBeVisible();
  await expect(launch.getByRole("button", { name: "Start session", exact: true })).toBeDisabled();

  // C10 (reached by clicks alone, C8): a folder outside any git repository cannot become a
  // project. The browser opens at the fixture Home; Up lands in the checkout, whose `plain`
  // link points at a folder under the system temp directory that no repository contains.
  await page.getByRole("navigation", { name: "Projects" }).getByRole("button", { name: "Add project" }).click();
  const manager = page.getByRole("dialog", { name: "Manage projects" });
  await manager.getByRole("button", { name: "Up", exact: true }).click();
  await manager.getByRole("list", { name: "Subfolders" }).getByRole("button", { name: /^plain/ }).click();
  await expect(manager.locator(".picker-path")).toHaveText(realpathSync(resolve(FIXTURE, "plain")));
  await expect(manager.getByText(/This folder is not a Git repository\. Create one first/)).toBeVisible();
  await expect(manager.getByRole("button", { name: "Use this folder" })).toBeDisabled();
  await manager.getByRole("button", { name: "Close Manage projects" }).click();
  await expect(manager).toHaveCount(0);

  // C8 + C1: browse to the fixture repository by clicks and save it; it is listed with no session.
  await addFixtureProject(page);
  const project = page.getByRole("button", { name: "Show only fixture" });
  await expect(project).toHaveText(/fixture\s*0$/);
  // cc-start-session-picker: a project with no worktrees has nothing to resume and says where to go.
  await expect(launch.locator("p.spawn-status")).toHaveText("Nothing to resume in fixture. Start a new one below.", { timeout: 15_000 });

  // C3: two starts in one project -> two sessions, two worktrees, both under the project.
  await launch.getByRole("button", { name: "Start session", exact: true }).click();
  await expect(page.getByText(/^Started fixture-1 in a new worktree at .*\/\.forge-worktrees\/fixture-fixture-1\.$/)).toBeVisible({ timeout: 15_000 });
  await launch.getByRole("button", { name: "Start session", exact: true }).click();
  await expect(page.getByText(/^Started fixture-2 in a new worktree at .*\/\.forge-worktrees\/fixture-fixture-2\.$/)).toBeVisible({ timeout: 15_000 });
  await expect(badge(page, "fixture-1")).toHaveText("fixture", { timeout: 15_000 });
  await expect(badge(page, "fixture-2")).toHaveText("fixture", { timeout: 15_000 });
  await expect(project).toHaveText(/fixture\s*2$/);
  expect(new Set(sessions().map((s) => s.root)).size).toBe(2);
  const firstRoot = sessions().find((s) => s.name === "fixture-1")!.root;

  // C11: end fixture-1 (the fixture's tmux), then start again with its typed name -> same worktree.
  alterFixture({ sessions: sessions().filter((s) => s.name !== "fixture-1") });
  await expect(page.getByRole("button", { name: /^fixture-1 · / })).toHaveCount(0, { timeout: 15_000 });
  await launch.getByLabel("Spawn name").fill("fixture-1");
  await launch.getByRole("button", { name: "Start session", exact: true }).click();
  await expect(page.getByText(/^Resumed existing worktree .*\/\.forge-worktrees\/fixture-fixture-1 for session fixture-1\.$/)).toBeVisible({ timeout: 15_000 });
  await expect(badge(page, "fixture-1")).toHaveText("fixture", { timeout: 15_000 });
  expect(sessions().find((s) => s.name === "fixture-1")!.root).toBe(firstRoot);

  // A typed name that is still running starts nothing (C3/C11).
  const before = sessions().length;
  await launch.getByLabel("Spawn name").fill("fixture-2");
  await launch.getByRole("button", { name: "Start session", exact: true }).click();
  await expect(page.getByText("Session fixture-2 is already running; nothing was started.")).toBeVisible({ timeout: 15_000 });
  expect(sessions().length).toBe(before);

  // cc-start-session-picker: end fixture-1 again. Without typing anything the dialog lists it (and
  // not the running fixture-2), and one click resumes the same worktree.
  alterFixture({ sessions: sessions().filter((s) => s.name !== "fixture-1") });
  await expect(page.getByRole("button", { name: /^fixture-1 · / })).toHaveCount(0, { timeout: 15_000 });
  const notRunning = launch.getByRole("list", { name: "Sessions not running in fixture" });
  const resumeOne = notRunning.getByRole("button", { name: "Resume fixture-1", exact: true });
  await expect(resumeOne).toBeVisible({ timeout: 15_000 });
  await expect(notRunning.getByRole("button", { name: "Resume fixture-2", exact: true })).toHaveCount(0);
  await expect(notRunning.getByText("fixture-2", { exact: true })).toHaveCount(0);
  await resumeOne.click();
  await expect(page.getByText(/^Resumed existing worktree .*\/\.forge-worktrees\/fixture-fixture-1 for session fixture-1\.$/)).toBeVisible({ timeout: 15_000 });
  await expect(badge(page, "fixture-1")).toHaveText("fixture", { timeout: 15_000 });
  expect(sessions().find((s) => s.name === "fixture-1")!.root).toBe(firstRoot);
  await expect(resumeOne).toHaveCount(0, { timeout: 15_000 });                    // live again: no longer listed

  // C4: removal, confirmed by name, removes the entry only; its sessions move to No project.
  await page.getByRole("navigation", { name: "Projects" }).getByRole("button", { name: "Manage projects" }).click();
  await manager.getByRole("button", { name: "Remove project" }).click();
  await expect(manager.getByText(/Remove fixture from Command Center\? Its folder, worktrees and live sessions are kept\./)).toBeVisible();
  await manager.getByRole("button", { name: "Cancel" }).click();
  await expect(project).toBeVisible();
  await manager.getByRole("button", { name: "Remove project" }).click();
  await manager.locator("footer").getByRole("button", { name: "Remove project" }).click();
  await expect(manager.getByText("fixture removed.")).toBeVisible({ timeout: 15_000 });
  await manager.getByRole("button", { name: "Close Manage projects" }).click();
  await expect(project).toHaveCount(0, { timeout: 15_000 });
  await expect(launch.getByText("Add a project first.")).toBeVisible();
  await expect(badge(page, "fixture-1")).toHaveText("No project", { timeout: 15_000 });
  await expect(badge(page, "fixture-2")).toHaveText("No project");
  expect(sessions().map((s) => s.name).sort()).toEqual(["fixture-1", "fixture-2"]);
  expect(existsSync(firstRoot)).toBe(true);
  expect(existsSync(resolve(FIXTURE, "fixture", ".git"))).toBe(true);
});

// C9: a dirty project directory never blocks a launch; the UI reports it.
test("a dirty project directory starts the worktree anyway and reports it", async ({ page }) => {
  test.setTimeout(60_000);
  alterFixture({ source_tracked_dirty: true });
  await page.goto("/");
  await addFixtureProject(page);
  await page.getByRole("dialog", { name: "Start a new session" }).getByRole("button", { name: "Start session", exact: true }).click();
  await expect(page.getByText(/Uncommitted changes in the project directory were not carried into the worktree\./)).toBeVisible({ timeout: 15_000 });
  await expect(badge(page, "fixture-1")).toHaveText("fixture", { timeout: 15_000 });
});
