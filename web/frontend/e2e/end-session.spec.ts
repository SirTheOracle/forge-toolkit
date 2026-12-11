import { expect, test } from "@playwright/test";
import { resetFixture } from "./helpers";
test.beforeEach(resetFixture);

// command-center-end-session qa-fix: a real click-through of End (never a live session —
// the fixture backend drives the real forge_end.py-shaped CLI contract in fixtures/cli.py).
// `resetFixture()` already seeds the session with one open ask and one open pipeline-log
// entry, so the preview's in-flight facts and will-close rows are populated by default.
const open = async (page: import("@playwright/test").Page) => {
  await page.goto("/");
  await page.getByRole("button", { name: /^forge-e2e/ }).click();
  await page.getByRole("button", { name: "End session", exact: true }).click();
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
  await expect(page.getByRole("button", { name: "End session", exact: true })).toHaveAttribute("aria-expanded", "false");

  await page.getByRole("button", { name: "End session", exact: true }).click();
  await expect(confirm).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(group).toHaveCount(0);

  // Neither cancel ran anything: the session is still live, not ended.
  await expect(page.getByRole("button", { name: /^forge-e2e/ })).toBeVisible();
});
