import { pausePipeline } from "./helpers";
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
    await pausePipeline(page);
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

test("at 800px the three columns stay side by side; at 390px the session pane drops below the rails", async ({ page }) => {
  await page.setViewportSize({ width: 800, height: 900 });
  await openSession(page);
  const rail = (await page.locator(".fi-rail").boundingBox())!;
  const inbox = (await page.locator(".fi-inbox").boundingBox())!;
  const pane = (await page.locator(".fi-detail").boundingBox())!;
  expect(rail.x + rail.width).toBeLessThanOrEqual(inbox.x + 1);
  expect(inbox.x + inbox.width).toBeLessThanOrEqual(pane.x + 1);
  await page.screenshot({ path: test.info().outputPath("desktop-800.png"), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  const narrowInbox = (await page.locator(".fi-inbox").boundingBox())!;
  const narrowPane = (await page.locator(".fi-detail").boundingBox())!;
  expect(narrowInbox.y + narrowInbox.height).toBeLessThanOrEqual(narrowPane.y + 1);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
  await page.screenshot({ path: test.info().outputPath("narrow.png"), fullPage: true });
});

test("at 390px the page scrolls vertically and the composer stays reachable at the end (container on #root)", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openSession(page);
  longConversation(4);
  await expect(page.locator(".conversation").getByText(/^answer 4:/)).toBeVisible({ timeout: 15_000 });
  expect(await page.evaluate(() => document.scrollingElement!.scrollHeight > window.innerHeight)).toBe(true);
  await page.evaluate(() => window.scrollTo(0, document.scrollingElement!.scrollHeight));
  await expect(page.locator(".composer-dock")).toBeInViewport();
  await expect(page.getByLabel("message")).toBeVisible();
});

for (const width of [1440, 390] as const) {
  test(`each panel collapses and expands on its own by keyboard at ${width}px, keeping the session and the draft`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await openSession(page);
    await page.getByLabel("message").fill("kept across layout toggles");
    const press = async (name: string) => { await page.getByRole("button", { name }).focus(); await page.keyboard.press("Enter"); };
    const paneWidth = async () => (await page.locator(".fi-detail").boundingBox())!.width;
    const open = await paneWidth();
    const states: [string, string][] = [["Collapse Projects panel", "Expand Projects panel"], ["Collapse Sessions panel", "Expand Sessions panel"],
      ["Expand Projects panel", "Collapse Projects panel"], ["Expand Sessions panel", "Collapse Sessions panel"]];
    for (const [now, next] of states) {
      await press(now);
      const toggle = page.getByRole("button", { name: next });
      await expect(toggle).toBeFocused();
      await expect(toggle).toHaveAttribute("aria-expanded", next.startsWith("Collapse") ? "true" : "false");
      await expect(page.locator("#forge-project-panel")).toBeVisible({ visible: !(await page.locator("[data-panel=projects][data-collapsed]").count()) });
      await expect(page.getByRole("heading", { name: /^forge-e2e/ })).toBeVisible();
      await expect(page.getByLabel("message")).toHaveValue("kept across layout toggles");
      if (width === 1440 && now === "Collapse Sessions panel") expect(await paneWidth()).toBeGreaterThan(open);
      for (const scheme of ["light", "dark"] as const) {
        await page.emulateMedia({ colorScheme: scheme });
        await page.screenshot({ path: info.outputPath(`panels-${width}-${now.replace(/ /g, "-")}-${scheme}.png`) });
      }
    }
    await expect(page.locator("#forge-project-panel button").first()).toBeVisible();
  });
}

function longConversation(turns: number) {
  for (let n = 1; n <= turns; n++) {
    fixtureCli("turn-start", "--name", "forge-e2e", "--text", `question ${n}: ${"please look at this. ".repeat(8)}`);
    fixtureCli("turn-complete", "--name", "forge-e2e", "--text", `answer ${n}: ${"here is what I found. ".repeat(10)}`);
  }
}

test("at 320px both independent panels and the composer remain reachable", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 700 });
  await openSession(page);
  const projects = page.getByRole("navigation", { name: "Projects" });
  const sessions = page.getByRole("region", { name: "Sessions", exact: true });
  const toggle = page.getByRole("button", { name: "Focus on thread" });
  const input = page.getByLabel("message");
  await input.fill("narrow draft");
  for (const [projectsFolded, sessionsFolded] of [[false, false], [true, false], [true, true], [false, true]]) {
    const projectsToggle = projects.getByRole("button", { name: /(?:Expand|Collapse) Projects panel/ });
    const sessionsToggle = sessions.getByRole("button", { name: /(?:Expand|Collapse) Sessions panel/ });
    if ((await projectsToggle.getAttribute("aria-expanded")) === String(projectsFolded)) await projectsToggle.press("Enter");
    if ((await sessionsToggle.getAttribute("aria-expanded")) === String(sessionsFolded)) await sessionsToggle.press("Enter");
    await toggle.press("Enter");
    await expect(page.getByRole("button", { name: "Restore panels" })).toBeFocused();
    await page.getByRole("button", { name: "Restore panels" }).press("Enter");
    await expect(projectsToggle).toHaveAttribute("aria-expanded", String(!projectsFolded));
    await expect(sessionsToggle).toHaveAttribute("aria-expanded", String(!sessionsFolded));
    expect((await sessions.boundingBox())!.height).toBeGreaterThan(30);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(321);
    await input.scrollIntoViewIfNeeded();
    await expect(input).toBeInViewport();
    await expect(input).toHaveValue("narrow draft");
  }
});

test("board read age and state are reachable by keyboard in the narrow header", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 700 });
  await openSession(page);
  const disclosure = page.locator(".fi-board-status");
  const summary = disclosure.locator("summary");
  await expect(summary).toBeVisible();
  await summary.press("Enter");
  await expect(disclosure.locator(".fi-pop")).toBeVisible();
  await expect(disclosure.locator(".fi-pop")).toContainText(/last (read|successful read)/i);
  await summary.press("Escape");
  await expect(disclosure.locator(".fi-pop")).toBeHidden();
  await expect(summary).toBeFocused();
});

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
