import { revealDelivery } from "./helpers";
import { expect, test } from "@playwright/test";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { FIXTURE, answerAsk, dispatchCalls, fixtureCli, removeAsk, resetFixture } from "./helpers";
test.beforeEach(resetFixture);

// One canonical list: a row's group is its data-group (Needs-you rows carry the needs accent).
const needs = (page: import("@playwright/test").Page) => page.locator('.fi-row[data-group="needs"]');
const running = (page: import("@playwright/test").Page) => page.locator('.fi-row[data-group="running"]');

function seedBeta() {
  const state = JSON.parse(readFileSync(resolve(FIXTURE, "fixture-state.json"), "utf8"));
  fixtureCli("seed-session", "--root", state.sessions[0].root, "--name", "forge-beta");
}

test("select and reply: Send and next moves to the other session that needs the owner", async ({ page }) => {
  seedBeta();
  await page.goto("/");
  await expect(needs(page).getByRole("button", { name: /^forge-e2e/ })).toBeVisible({ timeout: 15_000 });
  await expect(needs(page).getByRole("button", { name: /^forge-beta/ })).toBeVisible({ timeout: 15_000 });
  await needs(page).getByRole("button", { name: /^forge-e2e/ }).click();
  await answerAsk(page, "ask-alpha");
  await page.getByLabel("message").fill("take path A");
  await page.getByRole("button", { name: "Send and next", exact: true }).click();
  await expect(page.getByRole("button", { name: /^forge-beta/ })).toHaveAttribute("aria-pressed", "true", { timeout: 15_000 });
  await expect(page.getByRole("button", { name: "Send", exact: true })).toBeVisible();
});

test("a pane-0 dialog is a Terminal row that says to use the terminal (C8)", async ({ page }) => {
  await page.goto("/");
  fixtureCli("perm", "--name", "forge-e2e", "--question", "Allow the edit?", "--options", "yes,no");
  await expect(needs(page).getByRole("button", { name: /^forge-e2e .*Terminal: Answer in the terminal: Allow the edit\?/ }))
    .toBeVisible({ timeout: 15_000 });
});

test("an unconfirmed session with a limited pane-0 dialog on record needs the owner, reason Terminal (C12)", async ({ page }) => {
  removeAsk("alpha");                                   // no ask: the Summary state is unknown (as in the C5 case)
  const session = JSON.parse(readFileSync(resolve(FIXTURE, "fixture-state.json"), "utf8")).sessions[0];
  // A pane-0 permission record WITHOUT session_id/session_created: the backend gives it limited
  // identity, which never sets waiting_terminal (F4). Written at runtime; fixtures/ is unchanged.
  writeFileSync(resolve(FIXTURE, "fixture/.dev/attention", `perm.${session.name}.c12c12c1.json`), JSON.stringify({
    schema: "cc-attention/1", event: "permissionrequest", variant: "permission", session: session.name,
    root: session.root, pane_index: "0", role: "orchestrator", emitted_at: new Date().toISOString().replace(/\.\d+Z$/, "Z"),
    state: "needs-input", tool_name: "AskUserQuestion", command: "", command_hash: "00000000",
    question_snippet: "Allow the limited edit?", question_options: ["yes", "no"], question_count: 1,
  }));
  await page.goto("/");
  const row = needs(page).getByRole("button", { name: /^forge-e2e .*Terminal: Answer in the terminal: Allow the limited edit\?/ });
  await expect(row).toBeVisible({ timeout: 15_000 });
  await expect(row).not.toContainText(/\d+m|<1m/);       // a limited record has no wait time
  await row.click();
  await expect(page.getByRole("button", { name: /^Orchestrator activity/ })).toContainText("Status unconfirmed");
  const fleet = await (await page.request.get("/api/fleet")).json();
  expect(fleet.sessions[0].status).toBe("unknown");     // C12, not row 1 (waiting_terminal)
});

test("with its ask gone the session runs without the owner, unconfirmed (C5)", async ({ page }) => {
  removeAsk("alpha");
  await page.goto("/");
  const row = running(page).getByRole("button", { name: /^forge-e2e/ });
  await expect(row).toBeVisible({ timeout: 15_000 });
  await expect(row).toContainText("Unconfirmed");
  await page.getByRole("button", { name: /^Needs you/ }).click();
  await expect(page.getByText("Nothing needs you right now.")).toBeVisible();
});

test("a BLOCKED callback with no open ask is not a reason to need the owner, and no Blocked/Ready-for-PR reason exists (C3)", async ({ page }) => {
  removeAsk("alpha");
  const callbacks = readdirSync(resolve(FIXTURE, "fixture/.dev/forge-tmp/callbacks"));
  expect(callbacks.some((f) => f.startsWith("alpha-coding."))).toBe(true);     // the BLOCKED callback is still there
  await page.goto("/");
  await expect(running(page).getByRole("button", { name: /^forge-e2e/ })).toBeVisible({ timeout: 15_000 });
  await expect(page.locator(".fi-inbox").getByText(/Ready for PR|Blocked/)).toHaveCount(0);
});

test("brief out-of-scope items are absent: no Overview, palette, approve/quick-answer or stall (C1, C4, C5)", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: /^forge-e2e/ }).click();
  await expect(page.getByLabel("message")).toBeVisible();
  await expect(page.getByRole("button", { name: /Overview|^Inbox$/ })).toHaveCount(0);
  await expect(page.getByRole("tab")).toHaveCount(0);
  await expect(page.getByRole("button", { name: /Approve|Quick answer/i })).toHaveCount(0);
  await expect(page.getByText(/\bstall/i)).toHaveCount(0);
  await page.keyboard.press("Meta+k");
  await page.keyboard.press("Control+k");
  await expect(page.getByRole("dialog")).toHaveCount(0);                // no command palette
});

test("a terminal-only session offers no answer target, and its dialog has no buttons (C8, rule 12)", async ({ page }) => {
  removeAsk("alpha");
  fixtureCli("perm", "--name", "forge-e2e", "--question", "Allow the edit?", "--options", "yes,no");
  await page.goto("/");
  await needs(page).getByRole("button", { name: /^forge-e2e .*Terminal:/ }).click({ timeout: 15_000 });
  const dialog = page.locator(".terminal-required");
  await expect(dialog).toContainText("Answer in the terminal");
  await expect(dialog.getByRole("button")).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Answer .* instead$/ })).toHaveCount(0);
  await expect(page.getByText("Plain message to the orchestrator")).toBeVisible();
});

// cc-initiative-progress-bar: a companion, not an inversion — this fixture session has no plan, so it
// still shows no bar and no count (C6). The bar itself is e2e/initiative.spec.ts.
test("no plan: no bar and no count (C6)", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: /^forge-e2e/ }).click();
  await expect(page.getByLabel("message")).toBeVisible();
  await expect(page.getByRole("img")).toHaveCount(0);
  await expect(page.getByText(/\d+ of \d+/)).toHaveCount(0);
  await expect(page.getByRole("progressbar")).toHaveCount(0);
});

test("with an ask open and nothing chosen, Send is a plain message and the ask stays open (C13)", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: /^forge-e2e/ }).click();
  await expect(page.getByText(/Plain message/)).toBeVisible();
  const before = dispatchCalls().length;
  await page.getByLabel("message").fill("just a note");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await revealDelivery(page);
  await expect(page.getByText(/Delivered to pane 0/)).toBeVisible();
  const argv = dispatchCalls()[before]!;
  expect(argv[argv.length - 1]).toBe("just a note");
  expect(argv).not.toContain("--answers");
  await page.waitForTimeout(2500);
  await expect(page.locator(".question-tray").getByRole("button", { name: "Answer", exact: true })).toBeVisible();
  await expect(needs(page).getByRole("button", { name: /^forge-e2e/ })).toBeVisible();
});

test("an explicit answer choice and its draft survive a reload (C11)", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: /^forge-e2e/ }).click();
  await answerAsk(page, "ask-alpha");
  await page.getByLabel("message").fill("path B, after the reload");
  await page.reload();
  await expect(page.getByLabel("message")).toHaveValue("path B, after the reload", { timeout: 15_000 });
  await expect(page.getByText(/Answering ask-alpha/)).toBeVisible();
  const before = dispatchCalls().length;
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await revealDelivery(page);
  await expect(page.getByText(/Delivered to pane 0/)).toBeVisible();
  const argv = dispatchCalls()[before]!;
  expect(argv).toContain("--answers");
});
