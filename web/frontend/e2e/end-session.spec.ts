import { sessionActions } from "./helpers";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import { alterFixture, FIXTURE, fixtureCli, fixtureCliAsync, resetFixture } from "./helpers";
test.beforeEach(resetFixture);

/** Runs the real `end` CLI contract directly (no UI), the same one the confirm button hits,
 * so a notice's settled state can be asserted on a fresh page load without racing the
 * transient in-pane receipt (that path is already covered by the first test below). */
const endArgs = (name: string) => {
  const state = JSON.parse(readFileSync(resolve(FIXTURE, "fixture-state.json"), "utf8"));
  const session = state.sessions.find((row: { name: string }) => row.name === name);
  return ["end", name, "--expected-session-id", session.id, "--expected-incarnation", String(session.created)];
};
const endDirectly = (name: string) => fixtureCli(...endArgs(name));

// command-center-end-session qa-fix: a real click-through of End (never a live session —
// the fixture backend drives the real forge_end.py-shaped CLI contract in fixtures/cli.py).
// `resetFixture()` already seeds the session with one open ask and one open pipeline-log
// entry, so the preview's in-flight facts and will-close rows are populated by default.
const open = async (page: import("@playwright/test").Page) => {
  await page.goto("/");
  await page.getByRole("button", { name: /^forge-e2e/ }).click();
  await (await sessionActions(page)).getByRole("button", { name: "End session", exact: true }).click();
};

test("End: confirmation shows populated facts and names what will be lost, then the receipt", async ({ page }) => {
  await open(page);
  const confirm = page.getByRole("button", { name: "End session forge-e2e" });
  await expect(confirm).toBeVisible();

  const facts = page.locator("dl.end-facts");
  await expect(facts).toContainText("worker mid stage");
  await expect(facts).toContainText("open questions");
  const workerFact = page.locator(".end-facts > div").filter({ has: page.getByText("worker mid stage", { exact: true }) });
  await expect(workerFact.locator("dd")).toContainText("yes");
  const questionFact = page.locator(".end-facts > div").filter({ has: page.getByText("open questions", { exact: true }) });
  await expect(questionFact.locator("dd")).toContainText("yes");

  // Finding 1: the itemized list must name the slug/stage/worker and the question text, not a
  // bare "runtime item" or a lone kind word.
  const willClose = page.locator(".end-session ul").first();
  await expect(willClose).toContainText("Open question on alpha/coding: Choose a path");
  await expect(willClose).toContainText("Running — alpha/coding — worker codex-a");
  await expect(willClose).not.toContainText("runtime item");

  await confirm.click();
  await expect(page.getByText(/^End session: /)).toBeVisible();
  await expect(page.getByText("Session ended and cleanup completed.")).toBeVisible();
});

test("End: Keep session and Escape both cancel without ending, and Keep session starts focused", async ({ page }) => {
  await open(page);
  const confirm = page.getByRole("button", { name: "End session forge-e2e" });
  await expect(confirm).toBeVisible();
  const group = page.getByRole("group", { name: "Confirm ending session forge-e2e" });
  await expect(page.getByRole("button", { name: "Keep session" })).toBeFocused();

  await page.getByRole("button", { name: "Keep session" }).click();
  await expect(group).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Session actions" })).toBeFocused();

  await (await sessionActions(page)).getByRole("button", { name: "End session", exact: true }).click();
  await expect(confirm).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(group).toHaveCount(0);

  // Neither cancel ran anything: the session is still live, not ended.
  await expect(page.getByRole("button", { name: /^forge-e2e/ })).toBeVisible();
});

// qa-fix cycle 2, V-1/V-2: a real journal on disk (fixtures/cli.py now writes one, mirroring
// lib/forge_end.py's forge-end/1 schema), so the fleet notice itself -- not just the transient
// receipt -- is reachable through a fresh page load.
test("End: a clean notice shows the full component list, folded, expandable", async ({ page }) => {
  endDirectly("forge-e2e");
  await page.goto("/");
  const heading = page.getByRole("heading", { name: "Session forge-e2e ended" });
  await expect(heading).toBeVisible();
  const details = page.locator("details.end-components");
  await expect(details).not.toHaveAttribute("open", "");
  await details.locator("summary").click();
  for (const text of [/^session: done/, /^broker: nothing to do/, /^project lock: nothing to do/, /^verification: done/])
    await expect(details.locator("li", { hasText: text })).toBeVisible();
  await expect(page.getByRole("button", { name: "Dismiss" })).toBeEnabled();
});

test("End: the in-progress window shows an ending state with no recovery action", async ({ page }) => {
  alterFixture({ end_slow: true });
  // Backgrounded: the stub sleeps ~3.5s between writes (longer than the collector's own 2s
  // poll, FAST_TICK_S in collector.py, so a fleet refresh is guaranteed to land inside it).
  await fixtureCliAsync(...endArgs("forge-e2e"));
  await page.goto("/");
  const card = page.locator("article.end-notice");
  await expect(page.getByRole("heading", { name: "Ending session forge-e2e…" })).toBeVisible({ timeout: 8000 });
  await expect(card.getByRole("button")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Session forge-e2e ended" })).toBeVisible({ timeout: 15000 });
});

test("End: a run whose recorded process has already exited (crash right after the tmux kill) offers recovery, never a frozen 'Ending…' (V2-1)", async ({ page }) => {
  alterFixture({ end_crash: true });
  endDirectly("forge-e2e");
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Ending session forge-e2e…" })).toHaveCount(0);
  const card = page.locator("article.end-notice");
  await expect(card).toBeVisible();
  await expect(card.getByRole("button")).not.toHaveCount(0);
});

test("End: a partial result names the failed component up front and offers Finish cleanup", async ({ page }) => {
  alterFixture({ end_partial: true });
  endDirectly("forge-e2e");
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Session forge-e2e ended — cleanup incomplete" })).toBeVisible();
  await expect(page.locator("ul.end-bad li", { hasText: /pending work: could not check/ })).toContainText(
    "could not establish");
  await expect(page.getByRole("button", { name: "Finish cleanup" })).toBeEnabled();
});
