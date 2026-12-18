import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import { FIXTURE, removeAsk, resetFixture } from "./helpers";
test.beforeEach(resetFixture);

function currentSession() {
  return JSON.parse(readFileSync(resolve(FIXTURE, "fixture-state.json"), "utf8")).sessions[0];
}
function writeAsk(id: string, questionText: string, questionSnippet: string) {
  const s = currentSession();
  writeFileSync(resolve(FIXTURE, "fixture/.dev/attention", `${id}.json`), JSON.stringify({
    schema: "cc-attention/1", event: "ask", ask_id: id, session: s.name, root: s.root,
    emitted_at: "2024-01-01T00:00:00Z", slug: s.slug, stage: "coding", mode: "session-scope",
    question_sha256: id, question_text: questionText, question_snippet: questionSnippet,
  }));
}
const open = async (page: import("@playwright/test").Page) => {
  await page.goto("/");
  await page.getByRole("button", { name: /^forge-e2e/ }).click();
};

// I-A01: a long, unbroken first line must never force the session grid wider than the viewport.
test("a long single-line question stays inside the session view (I-A01)", async ({ page }) => {
  const longLine = "please look carefully at this one single unbroken sentence that keeps going "
    + "and going without any line breaks at all so that it is exactly the pathological shape a "
    + "real worker escalation written as flowing prose would actually take in production use today";
  removeAsk("alpha");
  writeAsk("ask-longq", longLine, longLine.slice(0, 80));
  await page.setViewportSize({ width: 1280, height: 720 });
  await open(page);
  await expect(page.locator(".ask-row").filter({ hasText: "please look carefully" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(1280);
  const sessionBox = (await page.locator(".session-view").boundingBox())!;
  const dockBox = (await page.locator(".composer-dock").boundingBox())!;
  expect(dockBox.width).toBeLessThanOrEqual(sessionBox.width + 1);
  const sendBox = (await page.getByRole("button", { name: "Send" }).boundingBox())!;
  expect(sendBox.x + sendBox.width).toBeLessThanOrEqual(1280);
  const dismissBox = (await page.locator(".ask-row").filter({ hasText: "please look carefully" })
    .getByRole("button", { name: "Dismiss" }).boundingBox())!;
  expect(dismissBox.x + dismissBox.width).toBeLessThanOrEqual(1280);
});

// I-A02: at a narrow viewport the collapsed tray must stay bounded (its own scroll) instead of
// growing with every open question, so it cannot by itself consume unlimited dock height.
// It does NOT, on its own, clear C2's full "newest message visible without scrolling" bar here:
// see qa-fix-report.md — the pre-existing fleet+session-summary stacking above the session pane
// (not part of this diff) already consumes most of a 375x812 viewport before the tray is drawn,
// and shrinking that is a layout rework, not the "small CSS change" this fix stays within.
test("the collapsed tray stays height-bounded at a narrow viewport with three open questions (I-A02)", async ({ page }) => {
  removeAsk("alpha");
  for (let n = 1; n <= 3; n++) {
    writeAsk(`ask-q${n}`, `Question number ${n}: should we proceed with option ${n} for the rollout?`,
      `Question number ${n}`);
  }
  await page.setViewportSize({ width: 375, height: 812 });
  await open(page);
  await expect(page.locator(".ask-block")).toHaveCount(3);
  await expect(page.locator(".questions-list > summary")).toContainText("3 questions");
  const tray = (await page.locator(".question-tray").boundingBox())!;
  expect(tray.height).toBeLessThanOrEqual(120);
});

// VQ-1/VQ-2: with three open questions plus a delivery receipt, the conversation must stay
// painted (not just "in bounds") and the reply box + Send must be reachable without scrolling.
// A bounding-box-only check (as I-A01 above does) is not enough: the box can be inside the
// viewport while clipped by a collapsed scroller or painted over by the dock, which is exactly
// what escaped the I-A01 and C2/C3 desktop checks before this fix (verification-report.yaml
// VQ-1/VQ-2). This asserts what is actually PAINTED (elementFromPoint) and REACHABLE (no
// scrolling needed) at all three sizes the fix targets.
for (const [width, height] of [[1280, 720], [1024, 700], [1440, 900]] as const) {
  test(`conversation and composer stay visible with three open questions and a receipt at ${width}x${height} (VQ-1, VQ-2)`,
    async ({ page }) => {
      removeAsk("alpha");
      for (let n = 1; n <= 3; n++) {
        writeAsk(`ask-q${n}`, `long question ${n} `.repeat(100), `Question ${n}`);
      }
      await page.setViewportSize({ width, height });
      await open(page);
      await expect(page.locator(".ask-block")).toHaveCount(3);
      await page.getByLabel("message").fill("status check");
      await page.getByRole("button", { name: "Send" }).click();
      await expect(page.getByText("Message delivered", { exact: true })).toBeVisible({ timeout: 15_000 });
      await expect(page.locator(".conversation").getByText("reply: status check")).toBeVisible({ timeout: 15_000 });

      // the newest conversation message is actually painted, not covered by the dock
      const paint = await page.evaluate(() => {
        const messages = document.querySelectorAll(".conversation .message");
        const newest = messages[messages.length - 1] as HTMLElement | undefined;
        if (!newest) return { found: false, covered: true, convHeight: 0 };
        const rect = newest.getBoundingClientRect();
        const hit = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
        const covered = !(hit && (hit === newest || newest.contains(hit)));
        const conv = document.querySelector(".conversation") as HTMLElement;
        return { found: true, covered, convHeight: conv.clientHeight };
      });
      expect(paint.found).toBe(true);
      expect(paint.covered).toBe(false);
      // The real guarantee is the line above (the newest reply is actually painted, not
      // covered) — this height floor is secondary, and measured (not assumed) at exactly 60 in
      // this scenario at both 1280x720 and 1024x700: with three open questions and a receipt,
      // the dock's own auto-sized track already wants more room than it has (bounded by its
      // `max-height: min(52vh, 30rem)`, styles.css `.composer-dock`), so it claims every byte
      // above this row's CSS floor regardless of what that floor's own value is — qa-fix round 2
      // (F2) tried restoring that floor from 60px to its original 120px and reverted it (it cost
      // a DIFFERENT, unrelated guarantee: C3's single open question stays unclipped at 1024x700,
      // which measurably breaks at 120px) — but confirmed, by re-measuring here, that the change
      // either way leaves this exact scenario alone: the dock's own demand is what binds, not
      // the row's floor. "Not covered" above is what the 60 is really standing in for.
      expect(paint.convHeight).toBeGreaterThanOrEqual(60);

      // the reply box and Send sit fully inside the viewport, with no scrolling
      const sendBox = (await page.getByRole("button", { name: "Send" }).boundingBox())!;
      const taBox = (await page.getByLabel("message").boundingBox())!;
      for (const box of [sendBox, taBox]) {
        expect(box.y).toBeGreaterThanOrEqual(0);
        expect(box.y + box.height).toBeLessThanOrEqual(height);
      }
      const sendHit = await page.evaluate(({ x, y }) => {
        const el = document.elementFromPoint(x, y) as HTMLElement | null;
        return el?.closest("button")?.textContent ?? null;
      }, { x: sendBox.x + sendBox.width / 2, y: sendBox.y + sendBox.height / 2 });
      expect(sendHit).toBe("Send");

      // the last question card's Dismiss can be scrolled into view inside the tray and clicked
      await page.locator(".questions-list > summary").click();
      const lastDismiss = page.locator(".ask-block").last().getByRole("button", { name: "Dismiss" });
      await lastDismiss.scrollIntoViewIfNeeded();
      await lastDismiss.click();
      await expect(page.getByText(/Question dismissed/)).toBeVisible({ timeout: 15_000 });
    });
}

// I-A03: Dismiss drives a real subprocess (the fixture's own `asks dismiss`) and the card is
// gone once the page is refreshed, closing the "no automated test exercises this" gap.
test("Dismiss removes the question for good (I-A03)", async ({ page }) => {
  await open(page);
  await expect(page.locator(".ask-block").filter({ hasText: "Choose a path for alpha" })).toBeVisible();
  await page.locator(".ask-block").filter({ hasText: "Choose a path for alpha" })
    .getByRole("button", { name: "Dismiss" }).click();
  await expect(page.getByText(/Question dismissed/)).toBeVisible({ timeout: 15_000 });
  await page.reload();
  await open(page);
  await expect(page.locator(".ask-block").filter({ hasText: "Choose a path for alpha" })).toHaveCount(0);
});
