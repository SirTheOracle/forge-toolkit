import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { mkdirSync, readFileSync, realpathSync, rmSync } from "node:fs";
import { resolve } from "node:path";
import { FIXTURE, addFixtureProject, fixtureCli, resetFixture } from "./helpers";

// command-center-project-inbox through the real entry points, against the disposable fixture.
test.beforeEach(resetFixture);

const rail = (page: Page) => page.getByRole("navigation", { name: "Projects" });
const rows = (page: Page) => page.getByRole("list", { name: "Sessions" }).locator(".fi-row-name");
/** A session rooted in the fixture's `plain` folder, which lives in the system temp dir: a test
 * session with no provable parent (an "Unassigned test session"). */
function seedTempSession(name: string, parent?: { root: string; session: string }) {
  const plain = realpathSync(resolve(FIXTURE, "plain"));
  for (const dir of [".dev/attention/payloads", ".dev/forge-tmp/callbacks"]) mkdirSync(resolve(plain, dir), { recursive: true });
  const stamp = parent ? ["--parent-root", parent.root, "--parent-session", parent.session] : [];
  fixtureCli("seed-session", "--root", plain, "--name", name, ...stamp);
  return () => rmSync(resolve(plain, ".dev"), { recursive: true, force: true });
}

test("the picker, the rail and the inbox agree on scope, counts and badges", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("button", { name: /^forge-e2e · / })).toBeVisible();
  await expect(page.getByRole("button", { name: /^forge-e2e · / }).locator(".row-project")).toHaveText("No project");
  await addFixtureProject(page);
  await expect(page.getByRole("button", { name: /^forge-e2e · / }).locator(".row-project")).toHaveText("fixture", { timeout: 15_000 });
  await expect(rail(page).getByRole("button", { name: "Show only fixture" })).toHaveText(/fixture\s*1$/);
  await expect(page.getByRole("button", { name: "All projects 1", expanded: false })).toBeVisible();
  await rail(page).getByRole("button", { name: "Show only fixture" }).click();
  await expect(page.getByRole("button", { name: "Projects", expanded: false })).toBeVisible();
  await expect(page.locator(".fi-chips .fi-chip")).toHaveText(["fixture"]);
  await expect(rows(page)).toHaveText(["forge-e2e"]);
  await expect(page.getByRole("button", { name: /^Needs you/ })).toContainText("1");
  await page.reload();
  await expect(page.locator(".fi-chips .fi-chip")).toHaveText(["fixture"]);                          // remembered (D10)
  await rail(page).getByRole("button", { name: "All projects 1" }).click();
  await expect(page.locator(".fi-chips")).toHaveCount(0);
});

test("tests stay hidden until disclosed; an unowned temp fixture sits under Unassigned test sessions", async ({ page }) => {
  const cleanup = seedTempSession("fbid1-e2e");
  try {
    await page.goto("/");
    const control = rail(page).getByRole("button", { name: "Unassigned test sessions (1)" });
    await expect(control).toBeVisible({ timeout: 15_000 });
    await expect(page.getByRole("button", { name: /^fbid1-e2e · / })).toHaveCount(0);
    await control.click();
    const row = page.getByRole("button", { name: /^fbid1-e2e · / });
    await expect(row).toContainText("Test");
    await expect(row).toContainText("No project");
    const fleet = await (await page.request.get("/api/fleet")).json();
    expect(fleet.projects.unassigned.map((u: { session_key: string }) => u.session_key))
      .not.toContain(fleet.sessions.find((s: { identity: { name: string } }) => s.identity.name === "fbid1-e2e").identity.key);
    await control.click();
    await expect(row).toHaveCount(0);
  } finally { cleanup(); }
});

test("a stamped test session sits under its parent project's Test sessions and names its parent (D3)", async ({ page }) => {
  const cleanup = seedTempSession("fbid2-e2e", { root: realpathSync(resolve(FIXTURE, "fixture")), session: "forge-e2e" });
  try {
    await page.goto("/");
    await addFixtureProject(page);
    const tests = rail(page).getByRole("button", { name: "Test sessions (1)" });
    await expect(tests).toBeVisible({ timeout: 15_000 });
    await expect(rail(page).getByRole("button", { name: /^Unassigned test sessions/ })).toHaveCount(0);   // never the fallback
    await expect(rail(page).getByRole("button", { name: "Show only fixture" })).toHaveText(/fixture\s*1$/); // regular count only
    await expect(page.getByRole("button", { name: /^fbid2-e2e · / })).toHaveCount(0);                         // hidden by default
    await tests.click();
    const row = page.getByRole("button", { name: /^fbid2-e2e · / });
    await expect(row).toContainText("Test");
    await expect(row.locator(".row-project")).toHaveText("fixture");
    await row.click();
    await expect(page.getByText("Test session started by forge-e2e")).toBeVisible();
    const fleet = await (await page.request.get("/api/fleet")).json();
    const card = fleet.sessions.find((s: { identity: { name: string } }) => s.identity.name === "fbid2-e2e");
    expect([card.identity.parent_root, card.identity.parent_session]).toEqual([realpathSync(resolve(FIXTURE, "fixture")), "forge-e2e"]);
    expect(fleet.projects.unassigned_tests).not.toContain(card.identity.key);
  } finally { cleanup(); }
});

test("Stop is on the selected row and targets that exact session", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: /^forge-e2e · / }).click();
  const stop = page.getByRole("button", { name: "Request stop for forge-e2e" });
  await expect(stop).toBeVisible();
  await expect(page.locator(".session-head").getByRole("button", { name: "Stop pipeline", exact: true })).toHaveCount(0);
  await stop.focus();
  await page.keyboard.press("Enter");                                                          // keyboard reachable
  await expect(page.getByText(/Stop REQUESTED/)).toBeVisible();
  const state = JSON.parse(readFileSync(resolve(FIXTURE, "fixture-state.json"), "utf8"));
  expect(state.sessions[0].name).toBe("forge-e2e");
});

test("Manage projects renames and re-points a project under the same id and the rail, chips and launch choices follow", async ({ page }) => {
  await page.goto("/");
  await addFixtureProject(page);
  const before = (await (await page.request.get("/api/fleet")).json()).projects.items[0];
  await rail(page).getByRole("button", { name: "Show only fixture" }).click();
  await rail(page).getByRole("button", { name: "Manage projects" }).click();
  const manager = page.getByRole("dialog", { name: "Manage projects" });
  await expect(manager.getByLabel("Project name")).toHaveValue("fixture");
  await manager.getByLabel("Project name").fill("renamed");
  await manager.getByRole("button", { name: "Save changes" }).click();
  await expect(manager.getByText("Project changes saved.")).toBeVisible();
  await manager.getByRole("button", { name: "Close Manage projects" }).click();
  await expect(rail(page).getByRole("button", { name: "Manage projects" })).toBeFocused();
  await expect(rail(page).getByRole("button", { name: "Show only renamed" })).toBeVisible({ timeout: 15_000 });
  await expect(page.locator(".fi-chips .fi-chip")).toHaveText(["renamed"]);
  await expect(page.getByRole("button", { name: /^forge-e2e · / }).locator(".row-project")).toHaveText("renamed");
  await page.getByRole("button", { name: "New session" }).click();
  await expect(page.getByRole("dialog", { name: "Start a new session" }).getByLabel("Spawn project"))
    .toHaveValue(before.id);
  const after = (await (await page.request.get("/api/fleet")).json()).projects.items[0];
  expect([after.id, after.name]).toEqual([before.id, "renamed"]);
  // A duplicate name is refused where it can be corrected, and the edit is kept.
  await rail(page).getByRole("button", { name: "Add project" }).click();
  await manager.getByLabel("Project name").fill("RENAMED");
  await expect(manager.getByRole("button", { name: "Create project" })).toBeDisabled();           // no folder yet
});

test("every stacked row owns its visible box: a neighbour's 44px hit area never takes a click from it (D11)", async ({ page }) => {
  await page.goto("/");
  await addFixtureProject(page);
  /** For each element: do its first and last visible pixel rows hit-test to the element itself? */
  const owns = (selector: string) => page.locator(selector).evaluateAll((els) => els.map((el) => {
    const r = el.getBoundingClientRect();
    const x = r.left + Math.min(r.width / 2, 24);
    return [r.top + 1, r.bottom - 1].every((y) => el.contains(document.elementFromPoint(x, y)));
  }));
  const railRows = await owns(".fi-rail .fi-project, .fi-rail .fi-test");
  expect(railRows.length).toBeGreaterThanOrEqual(5);                           // All, fixture, No project, Manage, Add
  expect(railRows).not.toContain(false);
  await page.getByRole("button", { name: "All projects 1", expanded: false }).click();
  const options = await owns(".fi-pop .fi-option");
  expect(options.length).toBeGreaterThanOrEqual(2);
  expect(options).not.toContain(false);
  await page.keyboard.press("Escape");
  await rail(page).getByRole("button", { name: "Manage projects" }).click();
  expect(await owns(".fi-manage-list .fi-project")).not.toContain(false);
});
