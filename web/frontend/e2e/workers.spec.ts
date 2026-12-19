import { expect, test } from "@playwright/test";
import type { Locator, Page } from "@playwright/test";
import { mkdirSync, rmSync } from "node:fs";
import { resolve } from "node:path";
import { FIXTURE, fixtureCli, resetFixture } from "./helpers";

// cc-worker-live-activity through the real backend worker loop, against the disposable fixture
// in its opt-in multi-seat mode (fixtures/cli.py: wide list-panes with @forge-worker receipts,
// per-pane REAL Step 0a screen captures, a fake ps table). Delays: every transition is stated at
// <= 6.0 s, stale at <= 8.5 s; the waits below add test-harness slack only. Codex seats run with
// --ask-for-approval never, so every dialog case uses a Claude seat.
const STATED_MS = 6000 + 3000;
const STALE_MS = 8500 + 3000;

test.beforeEach(async () => { await resetFixture(); fixtureCli("worker-mode"); });

const toggle = (page: Page) => page.getByRole("button", { name: /^Worker activity · / });
const row = (page: Page) => page.getByRole("region", { name: "Workers" });
const seat = (page: Page, label: string): Locator =>
  row(page).locator(".worker-seat").filter({ has: page.locator(".worker-name", { hasText: new RegExp(`^${label}$`) }) });
const word = (page: Page, label: string) => seat(page, label).locator(".worker-word");
const screenOf = (label: string, screen: string) => fixtureCli("worker-screen", "--name", "forge-e2e", "--seat", label, "--screen", screen);

async function open(page: Page, name = "forge-e2e") {
  await page.goto("/");
  await page.getByRole("button", { name: new RegExp(`^${name} · `) }).click();
  await expect(page.getByLabel("message")).toBeVisible();
  await expect(toggle(page)).toHaveAttribute("aria-expanded", "false", { timeout: STATED_MS });
  await toggle(page).click();
  await expect(row(page).getByRole("listitem")).toHaveCount(4, { timeout: STATED_MS });
}

test("idle -> working -> idle with no reload, within the stated delay", async ({ page }) => {
  await open(page);
  await expect(word(page, "claude-opus")).toHaveText("Idle", { timeout: STATED_MS });
  screenOf("claude-opus", "busy");
  await expect(word(page, "claude-opus")).toHaveText("Working", { timeout: STATED_MS });
  await expect(seat(page, "claude-opus").locator(".worker-trace")).toHaveAttribute("data-moving", "true");
  await expect(word(page, "claude-sonnet")).toHaveText("Idle");
  screenOf("claude-opus", "idle");
  await expect(word(page, "claude-opus")).toHaveText("Idle", { timeout: STATED_MS });
  await expect(row(page).locator('[data-moving="true"]')).toHaveCount(0);
});

test("a background command reads Working · background until its process ends", async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 700 });
  await open(page);
  fixtureCli("worker-bg", "--name", "forge-e2e", "--seat", "codex-a");
  await expect(word(page, "codex-a")).toHaveText("Working · background", { timeout: STATED_MS });
  await expect(seat(page, "codex-a").locator(".worker-trace")).toHaveAttribute("data-trace", "background");
  await expect(seat(page, "codex-a").locator(".worker-trace")).toHaveAttribute("data-moving", "false");
  // V-F1: at a real 4-column width the word must be VISIBLE, not clipped (no horizontal overflow of
  // its own state cell) — it previously ellipsised mid-word at 900/1024/1051 px.
  const state = seat(page, "codex-a").locator(".worker-state");
  const clipped = await state.evaluate((el) => el.scrollWidth > el.clientWidth);
  expect(clipped).toBe(false);
  fixtureCli("worker-bg", "--name", "forge-e2e", "--seat", "codex-a", "--off");
  await expect(word(page, "codex-a")).toHaveText("Idle", { timeout: STATED_MS });
});

test("a seat at a dialog is at a prompt, not working, even with a background command", async ({ page }) => {
  await open(page);
  fixtureCli("worker-bg", "--name", "forge-e2e", "--seat", "claude-sonnet");
  screenOf("claude-sonnet", "dialog_permission");
  await expect(word(page, "claude-sonnet")).toHaveText("At a permission prompt", { timeout: STATED_MS });
  await expect(seat(page, "claude-sonnet")).toHaveAttribute("aria-label", /^claude-sonnet: at a permission prompt(, \d+ (second|minute)s?)?, background command running$/);
  await expect(seat(page, "claude-sonnet").locator(".worker-trace")).toHaveAttribute("data-trace", "prompt");
  await expect(page.getByRole("button", { name: /^forge-e2e · .* · Workers: 1 at a prompt$/ })).toBeVisible();
});

test("an unreadable screen reads No live reading, never Idle or Working", async ({ page }) => {
  await open(page);
  screenOf("codex-b", "unknown");
  await expect(word(page, "codex-b")).toHaveText("No live reading", { timeout: STATED_MS });
  await expect(seat(page, "codex-b").locator(".worker-trace")).toHaveAttribute("data-trace", "unconfirmed");
});

test("a killed pane and an exited agent are not running", async ({ page }) => {
  await open(page);
  fixtureCli("worker-kill", "--name", "forge-e2e", "--seat", "codex-b");
  fixtureCli("worker-exit", "--name", "forge-e2e", "--seat", "claude-sonnet");
  await expect(word(page, "codex-b")).toHaveText("Pane is gone", { timeout: STATED_MS });
  await expect(word(page, "claude-sonnet")).toHaveText("Not running in its pane", { timeout: STATED_MS });
});

test("a lost backend turns every seat into No live reading, with nothing moving", async ({ page }) => {
  await open(page);
  screenOf("claude-opus", "busy");
  await expect(word(page, "claude-opus")).toHaveText("Working", { timeout: STATED_MS });
  await page.route("**/api/fleet", (route) => route.abort());
  await page.route("**/api/sessions/**", (route) => route.abort());
  await expect(row(page).locator(".worker-word", { hasText: "No live reading" })).toHaveCount(4, { timeout: STALE_MS });
  await expect(row(page).locator('[data-moving="true"]')).toHaveCount(0);
  await expect(row(page).getByText("Working")).toHaveCount(0);
});

test("reduced motion: nothing travels, every state stays distinguishable", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await open(page);
  screenOf("claude-opus", "busy");
  fixtureCli("worker-bg", "--name", "forge-e2e", "--seat", "codex-a");
  screenOf("claude-sonnet", "dialog_question");
  await expect(word(page, "claude-opus")).toHaveText("Working", { timeout: STATED_MS });
  await expect(word(page, "codex-a")).toHaveText("Working · background", { timeout: STATED_MS });
  await expect(word(page, "claude-sonnet")).toHaveText("At a question", { timeout: STATED_MS });
  const animation = await seat(page, "claude-opus").locator(".worker-trace")
    .evaluate((el) => getComputedStyle(el, "::after").animationName);
  expect(animation).toBe("none");
  const traces = await row(page).locator(".worker-trace").evaluateAll((els) => els.map((el) => el.getAttribute("data-trace")));
  expect(new Set(traces).size).toBe(4);
});

for (const scheme of ["dark", "light"] as const) {
  for (const height of [700, 560]) {
    test(`the compact worker summary clears the dock and the expanded seats stay reachable (${scheme}, 1024x${height})`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width: 1024, height });
      await open(page);
      fixtureCli("worker-bg", "--name", "forge-e2e", "--seat", "claude-sonnet");
      screenOf("claude-sonnet", "dialog_permission");
      screenOf("claude-opus", "busy");
      await expect(word(page, "claude-sonnet")).toHaveText("At a permission prompt", { timeout: STATED_MS });
      await expect(toggle(page)).toHaveAccessibleName(/1 working, 1 at a prompt/);
      await expect(seat(page, "claude-sonnet")).toContainText("Respond in this worker’s tmux pane.");
      await toggle(page).click();
      const before = (await toggle(page).boundingBox())!;
      expect(before.height).toBeLessThanOrEqual(36);
      screenOf("claude-sonnet", "idle");
      fixtureCli("worker-bg", "--name", "forge-e2e", "--seat", "claude-sonnet", "--off");
      await expect(toggle(page)).toHaveAccessibleName("Worker activity · 1 working", { timeout: STATED_MS });
      const after = (await toggle(page).boundingBox())!;
      expect(after.height).toBe(before.height);
      await toggle(page).click();
      await expect(word(page, "claude-sonnet")).toHaveText("Idle");
      const dock = (await page.locator(".composer-dock").boundingBox())!;
      expect(dock.y + dock.height).toBeLessThanOrEqual(height);
      await expect(page.getByLabel("message")).toBeInViewport();
      await expect(page.getByRole("button", { name: "Send", exact: true })).toBeInViewport();
    });
  }
}

test("a second session is unaffected", async ({ page }) => {
  const root = resolve(FIXTURE, "second-workers");
  for (const dir of [".dev/attention/payloads", ".dev/attention/archive", ".dev/forge-tmp/callbacks"]) mkdirSync(resolve(root, dir), { recursive: true });
  fixtureCli("seed-session", "--root", root, "--name", "workers-two");
  try {
    await open(page);
    screenOf("claude-opus", "busy");
    await expect(word(page, "claude-opus")).toHaveText("Working", { timeout: STATED_MS });
    await expect(page.getByRole("button", { name: /^forge-e2e · .* · Workers: 1 working$/ })).toBeVisible();
    await expect(page.getByRole("button", { name: /^workers-two · / })).not.toHaveAccessibleName(/Workers:/);
    await page.getByRole("button", { name: /^workers-two · / }).click();
    await expect(page.locator(".worker-word", { hasText: /^Working/ })).toHaveCount(0, { timeout: STATED_MS });
    await expect(page.locator(".worker-toggle[data-prompt]")).toHaveCount(0);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
