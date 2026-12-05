import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { collapseDiagnostics, expandDiagnostics, fixtureCli, resetFixture } from "./helpers";
test.beforeEach(resetFixture);

const rgb = (hex: string) => {
  const h = hex.trim().replace("#", "");
  return `rgb(${parseInt(h.slice(0, 2), 16)}, ${parseInt(h.slice(2, 4), 16)}, ${parseInt(h.slice(4, 6), 16)})`;
};
const token = (page: Page, name: string) =>
  page.evaluate((n) => getComputedStyle(document.documentElement).getPropertyValue(n), name);
const style = (page: Page, selector: string, prop: string) =>
  page.locator(selector).first().evaluate((el, p) => getComputedStyle(el).getPropertyValue(p), prop);

async function openSession(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: /^forge-e2e/ }).click();
  await expect(page.getByLabel("message")).toBeVisible();
}

test("the theme follows the system setting until the owner chooses, and the choice survives a reload", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/");
  await expect.poll(() => style(page, "body", "background-color")).toBe(rgb("#0f1217"));
  await expect(page.getByRole("button", { name: "Light theme" })).toBeVisible();
  await page.emulateMedia({ colorScheme: "light" });
  await expect.poll(() => style(page, "body", "background-color")).toBe(rgb("#fbfbfa"));
  await page.emulateMedia({ colorScheme: "dark" });
  await page.getByRole("button", { name: "Light theme" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await expect.poll(() => style(page, "body", "background-color")).toBe(rgb("#fbfbfa"));
  await expect(page.getByRole("button", { name: "Dark theme" })).toBeVisible();
});

for (const scheme of ["light", "dark"] as const) {
  test(`Details is styled from the tokens in the ${scheme} theme`, async ({ page }, info) => {
    await page.emulateMedia({ colorScheme: scheme });
    await openSession(page);
    await page.getByRole("button", { name: "Pause", exact: true }).click();
    await expect(page.locator(".receipt").first()).toBeVisible();
    await expandDiagnostics(page);
    await expect(page.getByRole("heading", { name: "Stage facts" })).toBeVisible();
    const text = rgb(await token(page, "--text"));
    const muted = rgb(await token(page, "--muted"));
    const line = rgb(await token(page, "--line"));
    const radii = ["8px", "10px", "14px", "16px"];
    // diagnostic table, a receipt, a feed entry and the sources list
    expect([text, muted]).toContain(await style(page, ".details-panel .fact", "color"));
    expect(await style(page, ".details-panel .fact dt", "color")).toBe(muted);
    expect(await style(page, ".receipt", "border-top-color")).toBe(line);
    expect(radii).toContain(await style(page, ".receipt", "border-top-left-radius"));
    expect([text, muted]).toContain(await style(page, ".details-panel .feed li", "color"));
    expect(await style(page, ".details-panel .feed li", "border-bottom-color")).toBe(line);
    const sources = ".details-panel .card:has(> h3:text-is('Sources'))";
    expect(await style(page, sources, "border-top-color")).toBe(line);
    expect(radii).toContain(await style(page, sources, "border-top-left-radius"));
    expect([text, muted]).toContain(await style(page, `${sources} dd`, "color"));
    await page.screenshot({ path: info.outputPath(`details-${scheme}.png`), fullPage: true });
  });
}

test("at 800px wide the inbox stacks above the session pane", async ({ page }) => {
  await page.setViewportSize({ width: 800, height: 900 });
  await openSession(page);
  const inbox = (await page.locator(".fleet").boundingBox())!;
  const pane = (await page.locator(".detail").boundingBox())!;
  expect(inbox.y + inbox.height).toBeLessThanOrEqual(pane.y + 1);
  await page.screenshot({ path: test.info().outputPath("narrow.png"), fullPage: true });
});

function longConversation(turns: number) {
  for (let n = 1; n <= turns; n++) {
    fixtureCli("turn-start", "--name", "forge-e2e", "--text", `question ${n}: ${"please look at this. ".repeat(8)}`);
    fixtureCli("turn-complete", "--name", "forge-e2e", "--text", `answer ${n}: ${"here is what I found. ".repeat(10)}`);
  }
}
const gapToBottom = (page: Page) =>
  page.locator(".conversation").evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight);

test("a long conversation scrolls inside the pane, opens at the newest message, and keeps the composer in view", async ({ page }, info) => {
  longConversation(14);
  await page.setViewportSize({ width: 1440, height: 900 });
  await openSession(page);
  await expect(page.locator(".transcript-list").getByText(/^answer 14:/)).toBeVisible({ timeout: 20_000 });
  const composer = (await page.locator(".composer-dock").boundingBox())!;
  expect(composer.y + composer.height).toBeLessThanOrEqual(900);
  await expect.poll(() => page.locator(".conversation").evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight))
    .toBeLessThanOrEqual(80);
  expect(await page.locator(".conversation").evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true);
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await page.screenshot({ path: info.outputPath(`app-${scheme}.png`) });
  }
});

test("a reply that arrives while Details is open is in view when Details closes", async ({ page }) => {
  longConversation(14);
  await page.setViewportSize({ width: 1440, height: 900 });
  await openSession(page);
  await expect(page.locator(".transcript-list").getByText(/^answer 14:/)).toBeVisible({ timeout: 20_000 });
  await expect.poll(() => gapToBottom(page)).toBeLessThanOrEqual(80);
  await expandDiagnostics(page);
  await expect(page.locator(".conversation")).toBeHidden();
  fixtureCli("turn-start", "--name", "forge-e2e", "--text", "question 15: one more thing");
  fixtureCli("turn-complete", "--name", "forge-e2e", "--text", `answer 15: ${"a long reply that arrived while Details was open. ".repeat(30)}`);
  await expect(page.locator(".transcript-list").getByText(/^answer 15:/)).toBeAttached({ timeout: 20_000 });
  await collapseDiagnostics(page);
  await expect(page.locator(".transcript-list").getByText(/^answer 15:/)).toBeVisible();
  await expect.poll(() => gapToBottom(page)).toBeLessThanOrEqual(80);
});
