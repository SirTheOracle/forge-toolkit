import { revealDelivery } from "./helpers";
import { expect, test } from "@playwright/test";
import { alterFixture, dispatchCalls, expandDiagnostics, fixtureCli, removeAsk, resetFixture, stubLines } from "./helpers";
test.beforeEach(resetFixture);

const open = async (page: import("@playwright/test").Page) => {
  await page.goto("/");
  await page.getByRole("button", { name: /^forge-e2e/ }).click();
};
/** The Orchestrator activity banner (command-center-activity-banner) replaced the stage line and
 * the summary strip; the latest reply is read from the transcript. */
const activityToggle = (page: import("@playwright/test").Page) => page.getByRole("button", { name: /^Orchestrator activity/ });
const banner = (page: import("@playwright/test").Page) => page.locator(".activity-detail");
const showActivity = async (page: import("@playwright/test").Page) => {
  if ((await activityToggle(page).getAttribute("aria-expanded")) !== "true") await activityToggle(page).click();
};

test("the conversation is shown by default, Details is collapsed, and the reply box is docked", async ({ page }) => {
  const transcriptRequests: string[] = [];
  page.on("request", (r) => { if (r.url().includes("/transcript")) transcriptRequests.push(r.url()); });
  await open(page);
  await expect(page.getByRole("heading", { name: /transcript/i })).toBeVisible();
  await expect(page.getByRole("button", { name: "Details", exact: true })).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByRole("button", { name: "Pause pipeline", exact: true })).toBeVisible();
  await expect(page.getByLabel("message")).toBeVisible();
  await expect.poll(() => transcriptRequests.length).toBeGreaterThan(0);
  const loaded = transcriptRequests.length;
  await page.waitForTimeout(4500);                                   // two polls
  expect(transcriptRequests.length).toBe(loaded);                    // once per revision, never per poll
});

test("a delivered reply clears the composer and appears in the transcript with delivery", async ({ page }) => {
  await open(page);
  const before = dispatchCalls().length;
  await page.getByLabel("message").fill("summarize the plan");
  await page.getByRole("button", { name: "Send" }).click();
  const delivery = page.locator(".delivery-outcome > summary");
  await expect(delivery).toHaveText("Message delivered");
  await expect(page.locator(".composer-dock > .dock-outcome")).toHaveCount(0);
  await delivery.click();
  await expect(page.getByText(/Delivered to pane 0/)).toBeVisible();
  await expect(page.getByText(/dispatch_id=cc-.* mode=inline/)).toBeVisible();
  await expect(page.getByLabel("message")).toHaveValue("", { timeout: 10_000 });
  expect(dispatchCalls().length).toBe(before + 1);
  await expect(page.locator(".transcript-list").getByText("reply: summarize the plan")).toBeVisible({ timeout: 15_000 });
  await expect(banner(page)).not.toContainText("reply: summarize the plan");          // the reply is history, not activity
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
  await revealDelivery(page);
  await expect(page.getByText(/Delivered to pane 0/)).toBeVisible();
  await expect(page.getByText(/delivery unconfirmed|queued · not yet received/).first()).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText(/received by the orchestrator/)).toHaveCount(0);
});

test("a terminal turn reports Working, then its reply becomes the latest update", async ({ page }) => {
  await open(page);
  // The fixture session has a standing actionable Forge ask throughout. Operator decision O4: an
  // open, fresh turn still reads Working, with the ask listed; once the turn completes the ask is
  // the headline again.
  fixtureCli("turn-start", "--name", "forge-e2e", "--text", "typed directly in pane 0");
  // The state is Working; with nothing running yet in the turn its label may read "Thinking".
  await expect(activityToggle(page)).toHaveAttribute("data-state", "working", { timeout: 15_000 });
  await expect(activityToggle(page).locator(".activity-label")).toHaveText(/^(Working|Thinking)$/);
  await expect(banner(page).locator(".activity-needs")).toContainText("Choose a path");  // working alongside an open ask: both signals
  // The standing ask keeps the row under "Needs you" whatever the turn state.
  await expect(page.locator('.fi-row[data-group="needs"]').getByRole("button", { name: /^forge-e2e/ })).toBeVisible();
  await expect(page.locator(".ask-block").filter({ hasText: "Choose a path for alpha" })).toBeVisible();  // the ask stays listed
  await expect(page.getByText(/Plain message/)).toBeVisible();
  await expect(page.locator(".question-tray").getByRole("button", { name: "Answer", exact: true })).toBeVisible();
  fixtureCli("turn-complete", "--name", "forge-e2e", "--text", "Here is the finished summary.");
  await expect(page.locator(".transcript-list").getByText("Here is the finished summary.")).toBeVisible({ timeout: 15_000 });
  await expect(activityToggle(page).getByText("Waiting for you", { exact: true })).toBeVisible();
  await expect(page.locator('.fi-row[data-group="needs"]').getByRole("button", { name: /^forge-e2e/ })).toBeVisible();
  await expect(page.getByText("typed directly in pane 0")).toBeVisible({ timeout: 15_000 });
});

test("V1: a verified tool call shows an in-thread Working row that clears when the turn ends", async ({ page }) => {
  await open(page);
  fixtureCli("turn-start", "--name", "forge-e2e", "--text", "do the thing");
  // A hook event with no tool running gives Thinking evidence without creating a work log.
  fixtureCli("tool-end", "--name", "forge-e2e");
  await expect(page.locator(".thinking-row")).toBeVisible({ timeout: 15_000 });
  await expect(page.locator(".working-row")).toHaveCount(0);
  // A verified tool call (hook-observed, not the model turn itself) replaces the Thinking row with
  // the mockup's compact in-thread Working row, carrying the live activity text.
  fixtureCli("tool-start", "--name", "forge-e2e", "--summary", "pytest -q");
  const workingRow = page.locator(".working-row");
  await expect(workingRow).toBeVisible({ timeout: 15_000 });
  await expect(workingRow).toContainText("Working");
  await expect(workingRow).toContainText("Running a command: pytest -q");
  await expect(page.locator(".thinking-row")).toHaveCount(0);
  fixtureCli("turn-complete", "--name", "forge-e2e", "--text", "done");
  await expect(page.locator(".working-row")).toHaveCount(0, { timeout: 15_000 });
});

test("F8: the Working label never wraps under the mockup's own long activity text, with no Orchestrator speaker column", async ({ page }) => {
  await page.setViewportSize({ width: 1258, height: 1105 });
  await open(page);
  fixtureCli("turn-start", "--name", "forge-e2e", "--text", "do the thing");
  // The exact mockup copy (mockup-working.png) that previously forced the flex-shrunk "Working"
  // label, and the "Orchestrator" label beside it, to break mid-word.
  fixtureCli("tool-start", "--name", "forge-e2e", "--summary", "Checking the test receipt against the Prep Pass settings");
  const workingRow = page.locator(".working-row");
  await expect(workingRow).toBeVisible({ timeout: 15_000 });
  await expect(workingRow).toContainText("Working");
  await expect(workingRow).toContainText("Checking the test receipt against the Prep Pass settings");
  await expect(workingRow.locator(".message-head")).toHaveCount(0);        // no speaker column, matching the mockup
  const labelLines = await workingRow.locator(".working-bubble strong").evaluate((el) => el.getClientRects().length);
  expect(labelLines).toBe(1);
});

test("the trusted pane-0 dialog lists its two exact actions without generic approval", async ({ page }) => {
  await open(page);
  fixtureCli("perm", "--name", "forge-e2e", "--question", "Which branch should I use?", "--options", "main,release");
  await expect(page.getByText("Answer in the terminal · pane 0")).toBeVisible({ timeout: 15_000 });
  await expect(page.locator('.fi-row[data-group="needs"]').getByRole("button", { name: /^forge-e2e.*Answer in the terminal: Which branch/ })).toBeVisible();
  await expect(activityToggle(page).getByText("Waiting for you in the terminal", { exact: true })).toBeVisible();
  await expect(banner(page).locator(".activity-needs")).toContainText("Answer in the terminal: Which branch should I use?");
  await expect(banner(page).locator(".activity-needs")).toContainText("+1 more");     // the standing ask stays reachable
  await expect(page.locator(".terminal-required").getByText("Which branch should I use?", {exact: true})).toBeVisible();
  await expect(page.getByText("release", { exact: true })).toBeVisible();
  const card = page.locator(".terminal-required").filter({ hasText: "Answer in the terminal · pane 0" });
  await expect(card.getByRole("button")).toHaveCount(2);
  await expect(card.getByRole("button", { name: "main", exact: true })).toBeVisible();
  await expect(card.getByRole("button", { name: "release", exact: true })).toBeVisible();
  await expect(card.getByRole("button", { name: /approve/i })).toHaveCount(0);
});

test("a worker permission notice is labelled by pane and never means the orchestrator waits", async ({ page }) => {
  alterFixture({ worker_perm: true });
  removeAsk("alpha");                                                // so nothing else holds the row in "Needs you"
  await open(page);
  await expect(page.locator(".open-items").getByText("A worker (pane 2) is waiting for terminal permission.")).toBeVisible({ timeout: 15_000 });
  await expect(page.locator('.fi-row[data-group="running"]').getByRole("button", { name: /^forge-e2e/ })).toBeVisible({ timeout: 15_000 });
  await expect(activityToggle(page).getByText("Waiting for you in the terminal", { exact: true })).toHaveCount(0);
  await expect(banner(page).locator(".activity-needs")).not.toContainText("pane 2");   // a worker notice is never Needs you
});

test("pipeline progress comes from session-proved bridge events", async ({ page }) => {
  await open(page);
  // A2: no trailing period before the " · " separator that joins it to the next qualifier.
  await showActivity(page);
  await expect(banner(page).getByText(/coding is pending · running status unconfirmed · not recently confirmed/)).toBeVisible({ timeout: 15_000 });
  fixtureCli("event", "--name", "forge-e2e", "--type", "DISPATCH", "--stage", "coding", "--worker", "codex-a");
  await expect(banner(page).getByText(/coding is running for alpha on codex-a/)).toBeVisible({ timeout: 15_000 });
});

test("the transcript route never runs a subprocess", async ({ page }) => {
  await open(page);
  await page.waitForTimeout(3000);
  const before = stubLines().filter((p) => p[1] !== "board").length;
  for (let i = 0; i < 5; i++) await page.request.get(page.url().replace(/\/?$/, "") + "/api/fleet");
  await page.waitForTimeout(2500);
  expect(stubLines().filter((p) => p[1] !== "board").length).toBe(before);
});

test("Pause is in the header, Stop on the selected row, and Details holds the diagnostics", async ({ page }) => {
  await open(page);
  await expect(page.locator(".session-head").getByRole("button", { name: "Pause pipeline", exact: true })).toBeVisible();
  await expect(page.getByRole("listitem").filter({ has: page.getByRole("button", { name: /^forge-e2e/ }) })
    .getByRole("button", { name: "Request stop for forge-e2e" })).toBeVisible();
  await expandDiagnostics(page);
  await expect(page.getByRole("heading", { name: "Stage facts" })).toBeVisible();
});

for (const colorScheme of ["light", "dark"] as const) {
  test(`groups progress while working and after the reply (${colorScheme})`, async ({ page }, info) => {
    removeAsk("alpha");
    await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
    await open(page);
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.getByLabel("message").fill("Review the verification run.");
    await page.getByRole("button", { name: "Send" }).click();
    await expect(page.locator(".delivery-outcome > summary")).toHaveText("Message delivered");
    // The real projection marks harness replies unpaired without exposing notification input.
    fixtureCli("harness-turn", "--name", "forge-e2e");
    for (let index = 1; index <= 11; index++) {
      fixtureCli("interim", "--name", "forge-e2e", "--key", `step-${index}`,
        "--text", `Progress update ${index}\n\nFull body of step ${index}.`);
    }
    fixtureCli("tool-start", "--name", "forge-e2e", "--summary", "pytest -q");
    const logs = page.locator(".transcript-list > .work-log");
    const log = logs.first();
    await expect(logs).toHaveCount(1, { timeout: 15_000 });
    await expect(log.getByText("Orchestrator is working")).toBeVisible();
    await expect(page.locator(".thinking-row, .working-row")).toHaveCount(0);
    await expect(log.locator(".work-log-preview > li")).toHaveCount(3);
    await expect(log.locator(".work-log-pulse")).toHaveCSS("animation-name", "none");
    const showAll = log.getByRole("button", { name: "Show all 11 steps" });
    await expect(showAll).toBeVisible({ timeout: 15_000 });
    await expect(log.getByText("Full body of step 11.", { exact: true })).toBeVisible();
    await page.screenshot({ path: info.outputPath("work-log-live.png") });

    const conversation = page.locator(".conversation");
    await showAll.scrollIntoViewIfNeeded();
    const before = await conversation.evaluate((el) => ({ top: el.scrollTop, height: el.scrollHeight }));
    await showAll.click();
    await expect(log.getByText("Full body of step 1.", { exact: true })).toBeVisible();
    await expect.poll(() => conversation.evaluate((el) => el.scrollHeight)).toBeGreaterThan(before.height);
    await expect.poll(() => conversation.evaluate((el) => el.scrollTop)).toBeCloseTo(before.top, 0);

    fixtureCli("turn-complete", "--name", "forge-e2e", "--text", "Verification is complete.");
    const disclosure = log.getByRole("button", { name: /Worked for .* · 11 steps/ });
    await expect(disclosure).toHaveAttribute("aria-expanded", "false", { timeout: 15_000 });
    await expect(logs).toHaveCount(1);
    const reply = page.locator(".transcript-list > li").last();
    await expect(reply).toContainText("Verification is complete.");
    await expect(reply.locator(".message-head time")).toHaveText(/\d{1,2}:\d{2}/);
    const note = "Could not be paired with a specific message; shown where it was recorded.";
    const provenance = reply.getByRole("button", { name: note });
    await expect(provenance).toHaveAttribute("title", note);
    await page.screenshot({ path: info.outputPath("work-log-collapsed.png") });
    await provenance.press("Enter");
    await expect(reply.getByText(note)).toBeVisible();
    await provenance.press("Enter");
    await disclosure.scrollIntoViewIfNeeded();
    const disclosureY = (await disclosure.boundingBox())!.y;
    await disclosure.press("Enter");
    await expect(disclosure).toHaveAttribute("aria-expanded", "true");
    await expect.poll(async () => (await disclosure.boundingBox())!.y).toBeCloseTo(disclosureY, 0);
    await expect(log.locator(".work-log-timeline > li")).toHaveCount(11);
    await expect(log.getByText("Full body of step 1.", { exact: true })).toBeVisible();
    await page.screenshot({ path: info.outputPath("work-log-opened.png") });
  });
}

test("F-005: a long unbroken token wraps instead of overflowing the activity banner or an interim body", async ({ page }) => {
  removeAsk("alpha");
  await open(page);
  const longToken = "x".repeat(150);
  fixtureCli("turn-start", "--name", "forge-e2e", "--text", "work request");
  fixtureCli("tool-start", "--name", "forge-e2e", "--summary", longToken);
  await expect(banner(page)).toContainText(longToken, { timeout: 5000 });
  await showActivity(page);
  const activity = banner(page).locator(".activity-now");
  await expect.poll(() => activity.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await expect.poll(() => banner(page).evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  fixtureCli("interim", "--name", "forge-e2e", "--key", "wide", "--text", `${longToken}\n\nFull body ${longToken}`);
  const body = page.locator(".work-log-preview > li").first();
  await expect(body).toBeVisible({ timeout: 5000 });
  await expect.poll(() => body.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
});

test("the open turn states its as-of time and final completion becomes newest", async ({ page }) => {
  removeAsk("alpha");
  await open(page);
  fixtureCli("turn-start", "--name", "forge-e2e", "--text", "work request");
  fixtureCli("interim", "--name", "forge-e2e", "--key", "preview", "--text", "Preview update");
  await expect(page.getByText(/messages shown as of/)).toBeVisible({ timeout: 5000 });
  fixtureCli("turn-complete", "--name", "forge-e2e", "--text", "Newest final response");
  await expect(page.getByText(/messages shown as of/)).toHaveCount(0, { timeout: 5000 });
  const rows = page.locator(".transcript-list > li");
  await expect(rows.last()).toContainText("Newest final response");
});

test("a real transcript tail append previews then closes without a duplicate", async ({ page }) => {
  removeAsk("alpha");
  await open(page);
  fixtureCli("turn-start", "--name", "forge-e2e", "--text", "tail request");
  fixtureCli("tail-append", "--name", "forge-e2e", "--key", "tail-one", "--text", "Live tail update");
  await expect(page.locator(".work-log-preview").getByText("Live tail update")).toBeVisible({ timeout: 5000 });
  await expect(page.locator(".transcript-list > .work-log")).toHaveCount(1);
  fixtureCli("turn-complete", "--name", "forge-e2e", "--text", "Final after tail");
  await expect(page.getByText("Live tail update")).toHaveCount(0, { timeout: 5000 });
  await expect(page.locator(".transcript-list > .work-log")).toHaveCount(0);
  await expect(page.locator(".transcript-list > li", { hasText: "Final after tail" })).toHaveCount(1);
});

test("session view, fleet card and inbox agree on background work", async ({ page }) => {
  removeAsk("alpha");
  await page.goto("/");
  await page.getByRole("button", { name: /^forge-e2e/ }).click();
  fixtureCli("agent-start", "--name", "forge-e2e", "--label", "digest agent");
  await expect(activityToggle(page)).toContainText("Waiting on background work", { timeout: 5000 });
  await expect(page.locator('.fi-row[data-group="running"]').getByRole("button", { name: /waiting on background work/i })).toBeVisible();
  const fleet = await (await page.request.get("/api/fleet")).json();
  expect(fleet.sessions[0].status).toBe("waiting_work");
});

test("auto-background fallback remains Idle and states the accepted limit", async ({ page }) => {
  removeAsk("alpha");
  await open(page);
  fixtureCli("untracked-background", "--name", "forge-e2e");
  // F2b: the label (Idle) and the preview's live qualifier (not tracked) are glanceable on the
  // collapsed toggle itself now, with no click needed to reach the detail panel.
  await expect(activityToggle(page)).toContainText(/Idle.*not tracked/i, { timeout: 5000 });
});
