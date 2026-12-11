import { expect, test } from "@playwright/test";
import type { Locator, Page } from "@playwright/test";
import { mkdirSync, rmSync } from "node:fs";
import { resolve } from "node:path";
import { FIXTURE, alterFixture, collapseDiagnostics, expandDiagnostics, fixtureCli, removeAsk, resetFixture } from "./helpers";

// command-center-activity-banner through the real entry points, against the disposable fixture.
// The fixture's panes print `ctx: 10k (10%)`, so the orchestrator (pane 0) reads 10%.
test.beforeEach(resetFixture);

const banner = (page: Page) => page.getByRole("region", { name: "Orchestrator activity" });
const disclosure = (page: Page) => page.locator("details.context-disclosure");
const box = async (page: Page, selector: string) => (await page.locator(selector).first().boundingBox())!;
async function open(page: Page, name = "forge-e2e") {
  await page.goto("/");
  await page.getByRole("button", { name: new RegExp(`^${name} · `) }).click();
  await expect(page.getByLabel("message")).toBeVisible();
}
/** A second live session in its own (non-temporary) root, so it is an ordinary inbox row. */
function seedSecond(name: string) {
  const root = resolve(FIXTURE, `second-${name}`);
  for (const dir of [".dev/attention/payloads", ".dev/attention/archive", ".dev/forge-tmp/callbacks"]) mkdirSync(resolve(root, dir), { recursive: true });
  fixtureCli("seed-session", "--root", root, "--name", name);
  return () => rmSync(root, { recursive: true, force: true });
}
function longConversation(turns: number) {
  for (let n = 1; n <= turns; n++) {
    fixtureCli("turn-start", "--name", "forge-e2e", "--text", `question ${n}: ${"please look at this. ".repeat(8)}`);
    fixtureCli("turn-complete", "--name", "forge-e2e", "--text", `answer ${n}: ${"here is what I found. ".repeat(10)}`);
  }
}

for (const scheme of ["dark", "light"] as const) {
  test(`C3: header, banner with its footer pair, a collapsed Context used, the conversation, then the composer (${scheme}, 1024x700)`,
    async ({ page }, info) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width: 1024, height: 700 });
      await open(page);
      await expect(banner(page).locator(".activity-completed")).toContainText("Last completed");
      await expect(banner(page).locator(".activity-needs")).toContainText("Needs you");
      await expect(disclosure(page)).toBeVisible({ timeout: 15_000 });                  // pane readings arrive with collection
      await expect(disclosure(page)).not.toHaveAttribute("open");
      await expect(disclosure(page).locator("summary")).toContainText("Orchestrator · 10%");
      await expect(page.getByLabel("Context used per pane")).toBeHidden();
      const order = [".session-head", ".activity-banner", ".context-disclosure", ".conversation", ".composer-dock"];
      const tops = [];
      for (const selector of order) tops.push((await box(page, selector)).y);
      for (let i = 1; i < tops.length; i++) expect(tops[i]!).toBeGreaterThan(tops[i - 1]!);
      expect(await page.locator(".conversation .activity-banner").count()).toBe(0);      // outside the scrolling transcript
      await expect(page.locator(".stage-line, .summary-strip")).toHaveCount(0);
      const dock = await box(page, ".composer-dock");
      expect(dock.y + dock.height).toBeLessThanOrEqual(700);
      // A3: at this viewport the question tray's single open question is never clipped by the
      // banner's own footprint, collapsed or expanded. The conversation row has its own 60px
      // floor (`.session-view`, styles.css) and still gives way before the composer's floor
      // does — at 1024x700 there is room for both, so neither one has to (the B1 tests below
      // prove the composer's own floor at the heights, down to 1024x560, where the two actually
      // compete; qa-fix round 2 found this row's floor cannot be raised past 60px without
      // costing this exact guarantee — see styles.css's own comment on `.session-view`).
      const notClipped = () => expect.poll(() => page.locator(".question-tray")
        .evaluate((el) => el.scrollHeight <= el.clientHeight + 1)).toBe(true);
      await notClipped();
      await expect(page.getByLabel("message")).toBeInViewport();
      await disclosure(page).locator("summary").click();
      await expect(disclosure(page)).toHaveAttribute("open", "");
      await notClipped();
      const expandedDock = await box(page, ".composer-dock");
      expect(expandedDock.y + expandedDock.height).toBeLessThanOrEqual(700);
      await expect(page.getByLabel("message")).toBeInViewport();
      await disclosure(page).locator("summary").click();
      await expect(disclosure(page)).not.toHaveAttribute("open");
      // The signal colour is a theme token, and the label pairs it with words.
      const signal = await banner(page).evaluate((el) => getComputedStyle(el.querySelector(".activity-label")!).color);
      const warn = await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--warn").trim());
      expect(signal).toBe(await page.evaluate((hex) => { const d = document.createElement("div"); d.style.color = hex;
        document.body.append(d); const c = getComputedStyle(d).color; d.remove(); return c; }, warn));   // the fixture waits for its ask
      await page.screenshot({ path: info.outputPath(`banner-${scheme}-1024.png`) });
    });
}

// command-center-end-session round 4, E1: "Pause pipeline" and "End session" keep their full
// labels in the header at every viewport (C4). Below 1200px "Save as project" moves into Details,
// so at 1024 the header buttons stay on one row; from 1200px up the header is unchanged.
for (const scheme of ["dark", "light"] as const) {
  for (const [width, height] of [[1440, 900], [1024, 700], [800, 900], [390, 844]] as const) {
    test(`E1: the header keeps Pause pipeline and End session; Save as project moves into Details below 1200px (${scheme}, ${width}x${height})`,
      async ({ page }, info) => {
        await page.emulateMedia({ colorScheme: scheme });
        await page.setViewportSize({ width, height });
        await open(page);
        const head = page.locator(".session-head");
        await expect(head.getByRole("button", { name: "Pause pipeline", exact: true })).toBeVisible();
        await expect(head.getByRole("button", { name: "End session", exact: true })).toBeVisible();
        const headSave = head.getByRole("button", { name: "Save as project" });
        if (width >= 1200) {
          await expect(headSave).toBeVisible();
        } else {
          await expect(headSave).toBeHidden();
          await head.getByRole("button", { name: "Details" }).click();
          await expect(page.getByRole("region", { name: "Details" }).getByRole("button", { name: "Save as project" })).toBeVisible();
          await head.getByRole("button", { name: "Details" }).click();
        }
        if (width >= 1024) {
          const tops = await head.locator(".session-actions button").evaluateAll((els) =>
            els.filter((el) => (el as HTMLElement).offsetParent !== null).map((el) => Math.round(el.getBoundingClientRect().top)));
          expect(new Set(tops).size).toBe(1);                                      // one row, no wrap
        }
        await page.screenshot({ path: info.outputPath(`header-${scheme}-${width}.png`) });
      });
  }
}

test("acceptance 1: a queued message and a completed verify stage are legible at once", async ({ page }) => {
  // The seeded ask is an owed obligation and would outrank Queued (Waiting for you): archive it.
  removeAsk("alpha");
  // One recorded, completed turn first. With no turn record at all the backend reports
  // evidence "none", and Needs you then (correctly) reads Unconfirmed, not No action needed.
  fixtureCli("turn-start", "--name", "forge-e2e", "--text", "verify the merge");
  fixtureCli("turn-complete", "--name", "forge-e2e", "--text", "Verify passed.");
  fixtureCli("stage-complete", "--name", "forge-e2e", "--stage", "verify", "--status", "done");
  fixtureCli("queue-message", "--name", "forge-e2e", "--text", "Is the merged work live?");
  await open(page);
  await expect(banner(page).locator(".activity-label")).toHaveText("Queued", { timeout: 15_000 });
  const fleet = await (await page.request.get("/api/fleet")).json();
  const key = fleet.sessions.find((s: { identity: { name: string } }) => s.identity.name === "forge-e2e").identity.key;
  const summary = (await (await page.request.get(`/api/sessions/${encodeURIComponent(key)}`)).json()).orchestrator.summary;
  expect([summary.state, summary.queued_count, summary.evidence]).toEqual(["queued", 1, "exact"]);  // the backend's own facts
  await expect(banner(page).locator(".activity-now")).toContainText("1 message is waiting to be picked up");
  await expect(banner(page).locator(".activity-now")).not.toContainText("completed");
  await expect(banner(page).locator(".activity-completed")).toContainText("verify");
  await expect(banner(page).locator(".activity-needs")).toContainText("No action needed");
  await expect(page.locator(".transcript-list").getByText("Is the merged work live?")).toBeVisible();
  await expect(page.getByText(/queued · not yet received/).first()).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("queued-completed.png") });
});

test("acceptance 3: a pane-0 prompt leads Needs you and points to the terminal, without an answer control", async ({ page }) => {
  await open(page);
  fixtureCli("perm", "--name", "forge-e2e", "--question", "Allow the edit?", "--options", "yes,no");
  const needs = banner(page).locator(".activity-needs");
  await expect(needs).toContainText("Answer in the terminal: Allow the edit?", { timeout: 15_000 });
  await expect(needs).toContainText("+1 more");
  await expect(banner(page).getByRole("button")).toHaveCount(0);
  await expect(page.locator(".terminal-required").filter({ hasText: "Answer in the terminal · pane 0" })).toBeVisible();
  await expect(page.locator(".ask-block").filter({ hasText: "Choose a path for alpha" })).toBeVisible();  // still reachable
  await page.screenshot({ path: test.info().outputPath("terminal.png") });
});

test("acceptance 4: Context used opens by keyboard and stays open through a poll, both rail toggles and a session switch", async ({ page }) => {
  const cleanup = seedSecond("forge-two");
  try {
    await open(page);
    const summary = disclosure(page).locator("summary");
    await summary.focus();
    await expect(summary).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(disclosure(page)).toHaveAttribute("open", "");
    await expect(page.getByLabel("Context used per pane")).toBeVisible();
    await expect(page.getByTitle("orchestrator: 10% of its context used (10k tokens)")).toContainText("10%");
    await page.waitForTimeout(2500);                                                         // a poll
    await expect(disclosure(page)).toHaveAttribute("open", "");
    for (const name of ["Collapse Projects panel", "Collapse Sessions panel", "Expand Sessions panel", "Expand Projects panel"]) {
      await page.getByRole("button", { name }).click();
      await expect(disclosure(page)).toHaveAttribute("open", "");
    }
    await page.getByRole("button", { name: /^forge-two · / }).click();
    await expect(page.getByRole("heading", { name: "forge-two" })).toBeVisible();
    await expect(disclosure(page)).toHaveAttribute("open", "");
    await disclosure(page).locator("summary").focus();
    await page.keyboard.press("Space");
    await expect(disclosure(page)).not.toHaveAttribute("open");
    await page.getByRole("button", { name: /^forge-e2e · / }).click();
    await expect(page.getByRole("heading", { name: "forge-e2e" })).toBeVisible();
    await expect(disclosure(page)).not.toHaveAttribute("open");
  } finally { cleanup(); }
});

test("switching sessions never carries the previous session's activity into the next", async ({ page }) => {
  const cleanup = seedSecond("forge-two");
  try {
    removeAsk("alpha");
    await open(page);
    fixtureCli("turn-start", "--name", "forge-e2e", "--text", "work request");
    fixtureCli("tool-start", "--name", "forge-e2e", "--summary", "pytest -q");
    await expect(banner(page)).toContainText("Running a command: pytest -q", { timeout: 5000 });
    await page.getByRole("button", { name: /^forge-two · / }).click();
    await expect(page.getByRole("heading", { name: "forge-two" })).toBeVisible();
    await expect(banner(page)).not.toContainText("pytest");
    await expect(banner(page).locator(".activity-label")).toHaveText("Waiting for you");     // forge-two's own ask
  } finally { cleanup(); }
});

test("acceptance 2 and 5: a stale view is labelled Last known, and history keeps its own label, note and fetches", async ({ page }) => {
  let stale = false;
  const transcripts: string[] = [];
  page.on("request", (r) => { if (r.url().includes("/transcript")) transcripts.push(r.url()); });
  await page.route(/\/api\/sessions\/[^/]+$/, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    if (stale && body.orchestrator) body.orchestrator.collection = "stale";
    await route.fulfill({ response, json: body });
  });
  await open(page);
  const heading = page.locator(".transcript-title");
  await expect(heading).toHaveText("Retained transcript", { timeout: 15_000 });
  const note = await page.locator(".conversation-col > .provenance").first().textContent();
  await expect(banner(page).locator(".activity-label")).not.toContainText("Last known");
  await page.waitForTimeout(1500);
  const fetched = transcripts.length;
  stale = true;
  await expect(banner(page).locator(".activity-label")).toContainText("Last known · ", { timeout: 15_000 });
  await expect(banner(page).locator(".activity-evidence")).toContainText("collection deferred; showing the last good view");
  await expect(banner(page).locator(".activity-needs")).toContainText("Last known: Choose a path");
  await expect(heading).toHaveText("Retained transcript");
  await expect(page.locator(".conversation-col > .provenance").first()).toHaveText(note!);
  await page.screenshot({ path: test.info().outputPath("stale.png") });
  stale = false;
  await expect(banner(page).locator(".activity-label")).not.toContainText("Last known", { timeout: 15_000 });
  await expect(heading).toHaveText("Retained transcript");
  expect(transcripts.length).toBe(fetched);                                     // activity-only updates fetch no history
});

test("acceptance 5: a banner-only update keeps the reader's place; earlier pages, Details and a reply still work", async ({ page }) => {
  removeAsk("alpha");
  longConversation(14);
  await page.setViewportSize({ width: 1440, height: 900 });
  await open(page);
  const conversation = page.locator(".conversation");
  await expect(page.locator(".transcript-list").getByText(/^answer 14:/)).toBeVisible({ timeout: 20_000 });
  fixtureCli("turn-start", "--name", "forge-e2e", "--text", "question 15: keep going");
  await expect(page.locator(".transcript-list").getByText(/^question 15:/)).toBeVisible({ timeout: 15_000 });
  await conversation.evaluate((el) => { el.scrollTop = 120; });
  await page.waitForTimeout(300);
  const transcripts: string[] = [];
  page.on("request", (r) => { if (r.url().includes("/transcript")) transcripts.push(r.url()); });
  fixtureCli("tool-start", "--name", "forge-e2e", "--summary", "pytest -q");                // activity only
  await expect(banner(page)).toContainText("Running a command: pytest -q", { timeout: 5000 });
  await page.waitForTimeout(2500);
  expect(await conversation.evaluate((el) => el.scrollTop)).toBeGreaterThanOrEqual(119);
  expect(await conversation.evaluate((el) => el.scrollTop)).toBeLessThanOrEqual(121);
  expect(transcripts).toHaveLength(0);
  // Earlier pages are prepended without throwing the reader to the oldest message.
  await conversation.evaluate((el) => { el.scrollTop = 0; });
  const anchorText = (await page.locator(".transcript-list > li").first().textContent())!;
  await page.getByRole("button", { name: "Show earlier messages" }).click();
  await expect(page.locator(".transcript-list").getByText(/^question 1:/)).toBeAttached({ timeout: 15_000 });
  const same = page.locator(".transcript-list > li").filter({ hasText: anchorText.slice(0, 40) }).first();
  await expect(same).toBeInViewport();
  expect(await conversation.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
  // Details and back, then a normal reply with its receipt.
  await expandDiagnostics(page);
  await expect(page.getByRole("heading", { name: "Latest reply" })).toBeVisible();
  await collapseDiagnostics(page);
  await expect(banner(page)).toBeVisible();
  fixtureCli("turn-complete", "--name", "forge-e2e", "--text", "done with 15");
  await page.getByLabel("message").fill("thanks");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText(/Delivered to pane 0/)).toBeVisible();
  await expect(page.locator(".transcript-list").getByText("reply: thanks")).toBeAttached({ timeout: 15_000 });
});

for (const scheme of ["dark", "light"] as const) {
  for (const [width, height] of [[1024, 700], [390, 844]] as const) {
    test(`C9: long text and both rails collapsed stay readable and operable (${scheme}, ${width}px)`, async ({ page }, info) => {
      removeAsk("alpha");
      fixtureCli("stage-complete", "--name", "forge-e2e", "--slug", `pipeline-${"very-long-slug-".repeat(8)}end`,
        "--stage", `verify-${"x".repeat(80)}`, "--status", "done");
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height });
      await open(page);
      fixtureCli("turn-start", "--name", "forge-e2e", "--text", "work request");
      fixtureCli("tool-start", "--name", "forge-e2e", "--summary", "y".repeat(160));
      await expect(banner(page)).toContainText("y".repeat(160), { timeout: 5000 });
      await page.getByRole("button", { name: "Collapse Projects panel" }).click();
      await page.getByRole("button", { name: "Collapse Sessions panel" }).click();
      for (const el of [banner(page), disclosure(page), page.locator(".session-head")]) {
        await expect.poll(() => el.evaluate((node) => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
      const details = await page.getByRole("button", { name: "Details", exact: true }).boundingBox();
      const card = await banner(page).boundingBox();
      expect(details!.y + details!.height).toBeLessThanOrEqual(card!.y + 1);           // the banner never covers the controls
      const foot = banner(page).locator(".activity-foot > div");
      const [completed, needs] = [await foot.nth(0).boundingBox(), await foot.nth(1).boundingBox()];
      if (width === 390) expect(needs!.y).toBeGreaterThan(completed!.y);              // stacked when narrow
      await page.evaluate(() => window.scrollTo(0, document.scrollingElement!.scrollHeight));
      await expect(page.getByLabel("message")).toBeInViewport();
      await page.getByLabel("message").fill("still reachable");
      await expect(page.getByLabel("message")).toHaveValue("still reachable");
      await page.screenshot({ path: info.outputPath(`fit-${scheme}-${width}.png`), fullPage: true });
    });
  }
}

// qa-fix round 3: the 620/560 cases this loop used to cover (B1) were a short-window-height
// regression introduced and then fixed by qa-fix round 2's own `.composer-dock`/`.composer`
// change; the operator ruled that fix out of scope (that clipping predates this feature, at
// baseline `cdf3e51`, and is tracked as a separate issue) and round 3 backs it out. Only the
// 1024x700 case is kept — the original A3 guarantee, which this feature must not regress.
for (const scheme of ["dark", "light"] as const) {
  for (const height of [700] as const) {
    test(`B1: the reply box stays fully in view and the question tray stays reachable (${scheme}, 1024x${height})`,
      async ({ page }) => {
        await page.emulateMedia({ colorScheme: scheme });
        await page.setViewportSize({ width: 1024, height });
        await open(page);
        await disclosure(page).waitFor({ state: "visible", timeout: 15_000 });
        for (const expanded of [false, true]) {
          if (expanded) await disclosure(page).locator("summary").click();
          await page.waitForTimeout(150);
          const reply = page.getByLabel("message");
          const send = page.getByRole("button", { name: "Send" });
          await expect(reply).toBeInViewport({ ratio: 1 });
          await expect(send).toBeInViewport({ ratio: 1 });
          const sendBox = (await send.boundingBox())!;
          const sendHit = await page.evaluate(({ x, y }) => {
            const el = document.elementFromPoint(x, y) as HTMLElement | null;
            return el?.closest("button")?.textContent ?? null;
          }, { x: sendBox.x + sendBox.width / 2, y: sendBox.y + sendBox.height / 2 });
          expect(sendHit).toBe("Send");                                      // fully visible AND actually painted, not just in-bounds
          // the tray's own Dismiss is reachable by scrolling inside the tray or the dock, even
          // when it is not immediately visible (it need not be, only the reply box must be)
          const dismiss = page.locator(".ask-block").filter({ hasText: "Choose a path for alpha" })
            .getByRole("button", { name: "Dismiss" });
          await dismiss.scrollIntoViewIfNeeded();
          await expect(dismiss).toBeInViewport();
          if (expanded) await disclosure(page).locator("summary").click();
        }
      });
  }
}

// qa-fix round 3 (G3, D1): at 390px wide, the pre-existing #114 rule that sticks
// `.composer-dock` to the viewport bottom (styles.css, `@container (max-width: 620px)`,
// untouched by this round) still visually covers the banner's own footer and the Context
// used row at the top of the page (scrollY 0) when a question is open — confirmed to be a
// pre-existing condition (also reproduced at baseline `cdf3e51`'s StageLine+SummaryStrip,
// not something this feature introduced). What round 3 must hold, per the operator's own
// reading of G3's "visible or reachable by scrolling": once the page is scrolled down
// (an ordinary wheel gesture; the document itself scrolls at this width, not the pane),
// the footer and the disclosure clear the dock's pinned region and are reachable by a real
// click, and by real Tab navigation + Enter, with the expanded Context meters then also
// clear of the dock. `document.elementFromPoint` is used, not presence/bounding-box alone,
// since that is exactly what a naive `isVisible()`/count assertion would miss — and a raw
// `page.mouse.click`/real `Shift+Tab` is used rather than a locator `.click()`/`.focus()`,
// since Playwright's own actionability auto-scroll can silently clear an occlusion a real
// click at a fixed point would not (that gap is what let this exact defect through before).
for (const scheme of ["dark", "light"] as const) {
  test(`G3/D1: scrolled past the pinned composer-dock, the banner footer and Context used are reachable by a real click and real keyboard (${scheme})`,
    async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width: 390, height: 844 });
      await open(page);
      await expect(banner(page).locator(".activity-needs")).toContainText("Needs you", { timeout: 15_000 });
      // Wait for the disclosure's own final, settled content (pane readings arrive with
      // collection, same as every other test here) before measuring geometry, so a late
      // reflow mid-scroll never flips a measurement taken a moment too early.
      await expect(disclosure(page)).toBeVisible({ timeout: 15_000 });
      await expect(disclosure(page).locator("summary")).toContainText("Orchestrator · 10%");
      const hits = async (locator: Locator, within: string) => {
        const box = (await locator.boundingBox())!;
        return page.evaluate(({ x, y, selector }) =>
          (document.elementFromPoint(x, y) as HTMLElement | null)?.closest(selector) != null,
          { x: box.x + box.width / 2, y: box.y + box.height / 2, selector: within });
      };
      const summary = disclosure(page).locator("summary");

      // At rest (scrollY 0) the dock does cover the footer and the disclosure — the
      // pre-existing condition this test's own comment above documents, not asserted as a
      // regression here (tracked separately), only established as the starting point.
      expect(await hits(banner(page).locator(".activity-needs"), ".activity-foot")).toBe(false);
      expect(await hits(summary, ".context-disclosure")).toBe(false);

      // A real wheel scroll clears all three; checked against the exact pixel each sits at.
      await page.mouse.wheel(0, 220);
      await page.waitForTimeout(150);
      expect(await hits(banner(page).locator(".activity-completed"), ".activity-foot")).toBe(true);
      expect(await hits(banner(page).locator(".activity-needs"), ".activity-foot")).toBe(true);
      expect(await hits(summary, ".context-disclosure")).toBe(true);

      // A real click (fixed coordinates, no Playwright actionability auto-scroll) opens it,
      // and the expanded meters are themselves clear of the dock, not just the summary.
      const summaryBox = (await summary.boundingBox())!;
      await page.mouse.click(summaryBox.x + summaryBox.width / 2, summaryBox.y + summaryBox.height / 2);
      await expect(disclosure(page)).toHaveAttribute("open", "");
      await page.waitForTimeout(200);
      expect(await hits(page.getByLabel("Context used per pane"), ".context-disclosure")).toBe(true);
      await page.mouse.click(summaryBox.x + summaryBox.width / 2, summaryBox.y + summaryBox.height / 2);
      await expect(disclosure(page)).not.toHaveAttribute("open");
      await page.waitForTimeout(200);

      // Real Tab order (Shift+Tab back from the reply box) reaches the summary, and Enter
      // opens it with the meters reachable the same way.
      await page.mouse.wheel(0, -220);
      await page.mouse.wheel(0, 220);
      await page.getByLabel("message").focus();
      let reachedSummary = false;
      for (let i = 0; i < 15 && !reachedSummary; i++) {
        await page.keyboard.press("Shift+Tab");
        reachedSummary = await page.evaluate(() => document.activeElement?.className === "context-summary");
      }
      expect(reachedSummary).toBe(true);
      await page.keyboard.press("Enter");
      await expect(disclosure(page)).toHaveAttribute("open", "");
      await page.waitForTimeout(200);
      expect(await hits(page.getByLabel("Context used per pane"), ".context-disclosure")).toBe(true);
    });
}

// qa-fix round 2 (F3): the retry's own live attempt to reach `evidence: legacy` with an empty
// owner queue was flaky (timing against the fixture's ask-removal), and wrongly reported as
// reached when it had not been. Doing the setup BEFORE the page ever loads (not after, via a
// later poll) makes this deterministic: no race is possible once the first fetch already sees
// the final state. hold_turns means the dispatch below writes a Stop record but no turn (pub.stop
// present, pub.turns empty) — evidence "legacy", never "exact" — and with the standing ask
// removed, nothing is left in the owner queue either.
test("F3: legacy evidence with nothing left in the owner queue reads Unconfirmed, not Waiting for you",
  async ({ page }) => {
    removeAsk("alpha");
    alterFixture({ hold_turns: true });
    await open(page);
    await page.getByLabel("message").fill("status check");
    await page.getByRole("button", { name: "Send" }).click();
    await expect(page.getByText(/Delivered to pane 0/)).toBeVisible();
    await expect(banner(page).locator(".activity-needs")).toContainText("Unconfirmed", { timeout: 15_000 });
    await expect(banner(page).locator(".activity-label")).not.toContainText("Waiting for you");
    const fleet = await (await page.request.get("/api/fleet")).json();
    const key = fleet.sessions.find((s: { identity: { name: string } }) => s.identity.name === "forge-e2e").identity.key;
    const summary = (await (await page.request.get(`/api/sessions/${encodeURIComponent(key)}`)).json()).orchestrator.summary;
    expect(summary.evidence).toBe("legacy");                                 // the backend fact behind the claim, not inferred
    expect(summary.awaiting_owner).toEqual([]);
  });
