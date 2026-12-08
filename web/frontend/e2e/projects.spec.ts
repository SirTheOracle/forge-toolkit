import { test, expect } from "@playwright/test";
import { existsSync, readFileSync, realpathSync } from "node:fs";
import { resolve } from "node:path";
import { FIXTURE, addFixtureProject, alterFixture, resetEmptyFixture } from "./helpers";

// command-center-project-sessions, end to end against the disposable fixture (never real Forge):
// C8 browse-and-pick, C10 non-git refusal, C1 zero-session project, C3 two starts -> two
// worktrees, C11 typed-name resume and the running-name refusal, C4 delete leaves everything.
test.beforeEach(resetEmptyFixture);

type FixtureSession = { name: string; root: string };
const sessions = (): FixtureSession[] => JSON.parse(readFileSync(resolve(FIXTURE, "fixture-state.json"), "utf8")).sessions;

test("a project is browsed to, started twice, resumed by name and deleted without touching its sessions", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/");
  await expect(page.getByText("Add a project first.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Start session", exact: true })).toBeDisabled();

  // C10 (reached by clicks alone, C8): a folder outside any git repository cannot become a
  // project. The browser opens at the fixture Home; Up lands in the checkout, whose `plain`
  // link points at a folder under the system temp directory that no repository contains.
  await page.getByText("Add project", { exact: true }).click();
  await page.getByRole("button", { name: "Up", exact: true }).click();
  await page.getByRole("list", { name: "Subfolders" }).getByRole("button", { name: /^plain/ }).click();
  await expect(page.locator(".picker-path")).toHaveText(realpathSync(resolve(FIXTURE, "plain")));
  await expect(page.getByText(/This folder is not a Git repository\. Create one first/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Use this folder" })).toBeDisabled();
  await page.getByText("Add project", { exact: true }).click();                 // close; the helper reopens at Home

  // C8 + C1: browse to the fixture repository by clicks and save it; it is listed with no session.
  await addFixtureProject(page);
  const project = page.getByRole("group", { name: "Project fixture" });
  await expect(project.getByText("No live sessions")).toBeVisible();

  // C3: two starts in one project -> two sessions, two worktrees, both under the project.
  await project.getByRole("button", { name: "Start session in fixture" }).click();
  await page.getByRole("button", { name: "Start session", exact: true }).click();
  await expect(page.getByText(/^Started fixture-1 in a new worktree at .*\/\.forge-worktrees\/fixture-fixture-1\.$/)).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: "Start session", exact: true }).click();
  await expect(page.getByText(/^Started fixture-2 in a new worktree at .*\/\.forge-worktrees\/fixture-fixture-2\.$/)).toBeVisible({ timeout: 15_000 });
  await expect(project.getByRole("button", { name: /^Open fixture-1 · fixture-fixture-1 · worktree/ })).toBeVisible({ timeout: 15_000 });
  await expect(project.getByRole("button", { name: /^Open fixture-2 · fixture-fixture-2 · worktree/ })).toBeVisible({ timeout: 15_000 });
  expect(new Set(sessions().map((s) => s.root)).size).toBe(2);
  const firstRoot = sessions().find((s) => s.name === "fixture-1")!.root;

  // C11: end fixture-1 (the fixture's tmux), then start again with its typed name -> same worktree.
  alterFixture({ sessions: sessions().filter((s) => s.name !== "fixture-1") });
  await expect(project.getByRole("button", { name: /^Open fixture-1/ })).toHaveCount(0, { timeout: 15_000 });
  await page.getByLabel("Spawn name").fill("fixture-1");
  await page.getByRole("button", { name: "Start session", exact: true }).click();
  await expect(page.getByText(/^Resumed existing worktree .*\/\.forge-worktrees\/fixture-fixture-1 for session fixture-1\.$/)).toBeVisible({ timeout: 15_000 });
  await expect(project.getByRole("button", { name: /^Open fixture-1 · fixture-fixture-1 · worktree/ })).toBeVisible({ timeout: 15_000 });
  expect(sessions().find((s) => s.name === "fixture-1")!.root).toBe(firstRoot);

  // A typed name that is still running starts nothing (C3/C11).
  const before = sessions().length;
  await page.getByLabel("Spawn name").fill("fixture-2");
  await page.getByRole("button", { name: "Start session", exact: true }).click();
  await expect(page.getByText("Session fixture-2 is already running; nothing was started.")).toBeVisible({ timeout: 15_000 });
  expect(sessions().length).toBe(before);

  // C4: delete removes the entry only.
  await project.getByRole("button", { name: "Delete project fixture" }).click();
  await expect(page.getByText(/Removes it from the Command Center only\. Its folder, worktrees and 2 running sessions are left as they are\./)).toBeVisible();
  await page.getByRole("button", { name: "Confirm delete fixture" }).click();
  await expect(page.getByRole("group", { name: "Project fixture" })).toHaveCount(0, { timeout: 15_000 });
  await expect(page.getByText("Add a project first.")).toBeVisible();
  const none = page.getByRole("group", { name: "No project" });
  await expect(none.getByText("fixture-1", { exact: true })).toBeVisible({ timeout: 15_000 });
  await expect(none.getByText("fixture-2", { exact: true })).toBeVisible();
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
  const project = page.getByRole("group", { name: "Project fixture" });
  await project.getByRole("button", { name: "Start session in fixture" }).click();
  await page.getByRole("button", { name: "Start session", exact: true }).click();
  await expect(page.getByText(/Uncommitted changes in the project directory were not carried into the worktree\./)).toBeVisible({ timeout: 15_000 });
  await expect(project.getByRole("button", { name: /^Open fixture-1 · fixture-fixture-1 · worktree/ })).toBeVisible({ timeout: 15_000 });
});
