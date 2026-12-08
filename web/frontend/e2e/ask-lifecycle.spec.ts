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
  // three collapsed cards lay out to ~280px unclipped; the bound must cut that well down.
  const tray = (await page.locator(".question-tray").boundingBox())!;
  expect(tray.height).toBeLessThanOrEqual(120);
});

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
