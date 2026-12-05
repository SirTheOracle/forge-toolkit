import { expect, test } from "@playwright/test";
import { alterFixture, dispatchCalls, expandDiagnostics, fixtureCli, resetFixture, stubLines } from "./helpers";
test.beforeEach(resetFixture);

const open = async (page: import("@playwright/test").Page) => {
  await page.goto("/");
  await page.getByRole("button", { name: /^forge-e2e/ }).click();
};

test("Summary is the default, diagnostics are collapsed, and the composer is in both tabs", async ({ page }) => {
  const transcriptRequests: string[] = [];
  page.on("request", (r) => { if (r.url().includes("/transcript")) transcriptRequests.push(r.url()); });
  await open(page);
  await expect(page.getByRole("tab", { name: "Summary" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("button", { name: "Session controls and diagnostics" })).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByRole("button", { name: "Pause" })).toHaveCount(0);
  await expect(page.getByText("Reply to orchestrator")).toBeVisible();
  await page.waitForTimeout(4500);                                   // two polls
  expect(transcriptRequests).toHaveLength(0);                        // fetched only in its tab
  await page.getByRole("tab", { name: "Transcript" }).click();
  await expect(page.getByText("Reply to orchestrator")).toBeVisible();
  await expect.poll(() => transcriptRequests.length).toBeGreaterThan(0);
});

test("a delivered reply clears the composer and appears in the transcript with delivery", async ({ page }) => {
  await open(page);
  const before = dispatchCalls().length;
  await page.getByLabel("message").fill("summarize the plan");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText(/Delivered to pane 0/)).toBeVisible();
  await expect(page.getByLabel("message")).toHaveValue("", { timeout: 10_000 });
  expect(dispatchCalls().length).toBe(before + 1);
  await expect(page.getByText("reply: summarize the plan")).toBeVisible({ timeout: 15_000 });  // Summary latest update
  await page.getByRole("tab", { name: "Transcript" }).click();
  // fixture sessions are created=1700000000 → older than retention → labelled, never hidden
  await expect(page.getByRole("heading", { name: "Retained transcript" })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText(/retention window/)).toBeVisible();
  const items = page.getByRole("listitem");
  await expect(items.filter({ hasText: "summarize the plan" }).filter({ hasText: "You" }).first()).toBeVisible();
  await expect(page.getByText(/received by the orchestrator/).first()).toBeVisible();
  await expect(items.filter({ hasText: "reply: summarize the plan" }).filter({ hasText: "Orchestrator" }).first()).toBeVisible();
});

test("a held dispatch is shown as not yet received", async ({ page }) => {
  alterFixture({ hold_turns: true });
  await open(page);
  await page.getByLabel("message").fill("hold this");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText(/Delivered to pane 0/)).toBeVisible();
  await page.getByRole("tab", { name: "Transcript" }).click();
  await expect(page.getByText(/delivery unconfirmed|queued · not yet received/).first()).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText(/received by the orchestrator/)).toHaveCount(0);
});

test("a terminal turn reports Working, then its reply becomes the latest update", async ({ page }) => {
  await open(page);
  // The fixture session has a standing actionable Forge ask throughout. Operator decision O4: an
  // open, fresh turn still reads Working, with the ask listed; once the turn completes the ask is
  // the headline again.
  fixtureCli("turn-start", "--name", "forge-e2e", "--text", "typed directly in pane 0");
  await expect(page.locator(".status").getByText("Working", { exact: true })).toBeVisible({ timeout: 15_000 });
  // The standing ask keeps the row under "Needs you" whatever the turn state.
  await expect(page.getByRole("region", { name: "Needs you" }).getByRole("button", { name: /^forge-e2e/ })).toBeVisible();
  await expect(page.getByText(/also waiting for your reply/)).toBeVisible();
  await expect(page.getByLabel("answer ask-alpha")).toBeVisible();      // the ask stays listed
  fixtureCli("turn-complete", "--name", "forge-e2e", "--text", "Here is the finished summary.");
  await expect(page.getByText("Here is the finished summary.")).toBeVisible({ timeout: 15_000 });
  await expect(page.locator(".status").getByText("Waiting for you", { exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "Needs you" }).getByRole("button", { name: /^forge-e2e/ })).toBeVisible();
  await expect(page.getByText("Latest update")).toBeVisible();
  await page.getByRole("tab", { name: "Transcript" }).click();
  await expect(page.getByText("typed directly in pane 0")).toBeVisible({ timeout: 15_000 });
});

test("a pane-0 dialog is terminal required with its question and options, and has no approve control", async ({ page }) => {
  await open(page);
  fixtureCli("perm", "--name", "forge-e2e", "--question", "Which branch should I use?", "--options", "main,release");
  await expect(page.getByText("Terminal required · pane 0")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("Waiting for you in the terminal")).toBeVisible();
  await expect(page.getByText("Which branch should I use?").first()).toBeVisible();
  await expect(page.getByText("release", { exact: true })).toBeVisible();
  const card = page.locator(".terminal-required").filter({ hasText: "Terminal required · pane 0" });
  await expect(card.getByRole("button")).toHaveCount(0);
});

test("a worker permission notice is labelled by pane and never means the orchestrator waits", async ({ page }) => {
  alterFixture({ worker_perm: true });
  await open(page);
  await expect(page.getByText("Terminal required · pane 2")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("Waiting for you in the terminal")).toHaveCount(0);
});

test("pipeline progress comes from session-proved bridge events", async ({ page }) => {
  await open(page);
  await expect(page.getByText(/coding is pending · running status unconfirmed\./)).toBeVisible({ timeout: 15_000 });
  fixtureCli("event", "--name", "forge-e2e", "--type", "DISPATCH", "--stage", "coding", "--worker", "codex-a");
  await expect(page.getByText(/coding is running for alpha on codex-a/)).toBeVisible({ timeout: 15_000 });
});

test("the transcript route never runs a subprocess", async ({ page }) => {
  await open(page);
  await page.getByRole("tab", { name: "Transcript" }).click();
  await page.waitForTimeout(3000);
  const before = stubLines().filter((p) => p[1] !== "board").length;
  for (let i = 0; i < 5; i++) await page.request.get(page.url().replace(/\/?$/, "") + "/api/fleet");
  await page.getByRole("tab", { name: "Summary" }).click();
  await page.getByRole("tab", { name: "Transcript" }).click();
  await page.waitForTimeout(2500);
  expect(stubLines().filter((p) => p[1] !== "board").length).toBe(before);
});

test("diagnostics still hold every control and the existing feed", async ({ page }) => {
  await open(page);
  await expandDiagnostics(page);
  for (const name of ["Pause", "Stop"]) await expect(page.getByRole("button", { name })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Stage facts" })).toBeVisible();
});
