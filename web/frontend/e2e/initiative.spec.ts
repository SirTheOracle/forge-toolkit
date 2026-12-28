import { sessionActions } from "./helpers";
import { expect, test } from "@playwright/test";
import type { Locator, Page } from "@playwright/test";
import { expandDiagnostics, fixtureCli, FIXTURE, removeAsk, resetFixture, writeFixtureFile } from "./helpers";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
test.beforeEach(resetFixture);

// cc-initiative-progress-bar §9.1 end to end, and the pre-PR real-product evidence of S20 / §9.4: a
// screenshot per §3 ledger row lands in this test's output directory. The fixture root gets the
// files the bridge writes (record, selection, log rows) through writeFixtureFile; the real bridge
// rules that produce them are proven in tests/forge-bridge. Run from a short .forge-worktrees/<short>
// path: a long checkout path produces false failures (empty fleet, mass timeouts).

const SESSION = "forge-e2e";
const INC = "1700000000";                       // fixtures/cli.py stamps every seeded session with it
const RUN = "r-20300101T000000Z-e2e0";
const T0 = "2030-01-01T00:00:00Z";
const ts = (n: number) => `2030-01-01T00:${String(n).padStart(2, "0")}:00Z`;

type Step = Record<string, unknown>;
const BUILD: Step[] = [
  { id: "proposal", title: "Proposal", stages: ["proposal", "proposal-lite"] },
  { id: "review", title: "Review", stages: ["review"] },
  { id: "incorporate", title: "Incorporate", stages: ["incorporate"] },
  { id: "implementation", title: "Implementation plan", stages: ["implementation"], rework: ["impl-revise"] },
  { id: "impl-review", title: "Implementation review", stages: ["impl-review"] },
  { id: "coding", title: "Coding", stages: ["coding-author", "coding"], task_noun: "commit group" },
  { id: "qa", title: "QA", stages: ["qa"], rework: ["qa-fix-author", "qa-fix", "qa-retry"] },
  { id: "verify", title: "Verify", stages: ["verify"], done_markers: ["CLEAR"] },
  { id: "pr", title: "Pull request", kind: "pr" },
];
const QUICK_FIX: Step[] = [
  { id: "reproduce", title: "Reproduce", stages: ["fix-reproduce"], skipped_at: T0, skip_reason: "started at fix-code" },
  { id: "investigate", title: "Investigate", stages: ["fix-investigate"], skipped_at: T0, skip_reason: "started at fix-code" },
  { id: "plan", title: "Fix plan", stages: ["fix-plan"], skipped_at: T0, skip_reason: "started at fix-code" },
  { id: "plan-review", title: "Plan review", stages: ["fix-plan-review"], skipped_at: T0, skip_reason: "started at fix-code" },
  { id: "fix", title: "Fix", stages: ["fix-code"], task_noun: "commit group" },
  { id: "fix-qa", title: "Fix QA", verdict_source: "fix-manifest", verdict_stages: ["fix-qa", "fix-qa-retry"], verdict_pass: ["PASS"] },
  { id: "pr", title: "Pull request", kind: "pr" },
];

function record(slug: string, kind: "build" | "fix" | "adhoc", steps: Step[], over: Record<string, unknown> = {},
  owners = [SESSION]) {
  return { schema: "forge-initiative/2", id: slug, title: `Initiative ${slug}`, kind, end_result: kind === "adhoc" ? "Shipped" : "",
    status: "active", closed_reason: null, created_at: T0, updated_at: T0,
    run: { id: RUN, started_at: T0, log_floor: 0, log_anchor: null,
      owners: owners.map((session) => ({ session, incarnation: INC, since: T0 })) },
    steps, attempts: [], prs: [], ...over };
}
const writeRecord = (rec: { id: string }) => writeFixtureFile(`.dev/initiatives/${rec.id}.yml`, rec);
function select(slug: string, session = SESSION, incarnation = INC) {
  writeFixtureFile(`.dev/initiatives/selection.${session}.yml`, { schema: "forge-initiative-selection/1", session,
    incarnation, slug, run_id: RUN, selected_at: T0 });
}
const done = (stage: string, n: number, message = "see report") => ({ timestamp: ts(n), stage, from: "claude", to: "claude-opus",
  session: SESSION, incarnation: INC, response: `FORGE_DONE: ${stage} — ${message}` });
const open = (stage: string, n: number) => ({ ...done(stage, n), response: null });
// Round 5 B1: a captured verdict names its row by the row's anchor fingerprint (lib fingerprint():
// sha256 of the canonical JSON of the anchor fields, each as its string form or null).
const ANCHOR_FIELDS = ["delivery_id", "from", "incarnation", "session", "stage", "timestamp", "to"];
const rowFp = (row: Record<string, unknown>) => "sha256:" + createHash("sha256").update(JSON.stringify(Object.fromEntries(
  ANCHOR_FIELDS.map((k) => [k, row[k] === undefined || row[k] === null ? null : String(row[k])])))).digest("hex");
const writeLog = (slug: string, entries: unknown[]) => writeFixtureFile(`.dev/proposals/${slug}/forge-log.yml`, { pipeline: slug, entries });

const strip = (page: Page) => page.locator(".session-summary .initiative-strip");
const stripBar = (page: Page) => strip(page).getByRole("progressbar");
const rowMini = (page: Page, name: string) => page.locator(".fi-row").filter({ has: page.getByRole("button", { name: new RegExp(`^${name} `) }) })
  .locator(".fi-row-meta > .fi-initiative > .initiative-mini .initiative-bar");
const detailsMini = (page: Page) => page.locator(".initiative-detail .initiative-mini .initiative-bar");

/** Measured filled share of a track: summed widths of whole done segments over summed widths of all
 * segments (the gaps belong to neither). Also proves every segment has the same width. */
async function share(bar: Locator): Promise<[number, number, number]> {
  return bar.evaluate((el) => {
    const segs = Array.from(el.querySelectorAll<HTMLElement>(".initiative-seg"));
    const widths = segs.map((s) => s.getBoundingClientRect().width);
    const filled = segs.filter((s) => s.dataset.state === "done").reduce((n, s) => n + s.getBoundingClientRect().width, 0);
    const spread = Math.max(...widths) - Math.min(...widths);
    return [filled / widths.reduce((a, b) => a + b, 0), segs.length, spread];
  });
}
async function expectShare(bar: Locator, doneN: number, total: number) {
  await expect.poll(async () => (await share(bar))[1], { timeout: 15_000 }).toBe(total);
  const [ratio, , spread] = await share(bar);
  expect(spread).toBeLessThanOrEqual(1);
  expect(ratio).toBeCloseTo(doneN / total, 2);
}
async function shot(page: Page, name: string) {
  await page.screenshot({ path: test.info().outputPath(`${name}.png`), fullPage: false });
}
async function openSession(page: Page, name = SESSION) {
  await page.goto("/");
  await page.getByRole("button", { name: new RegExp(`^${name} `) }).first().click();
  await expect(page.getByLabel("message")).toBeVisible();
}

test("C1: the bar is in the pane, on the inbox row in both groups and on the Details row; the header names it", async ({ page }) => {
  const state = JSON.parse(readFileSync(resolve(FIXTURE, "fixture-state.json"), "utf8"));
  fixtureCli("seed-session", "--root", state.sessions[0].root, "--name", "forge-beta");
  removeAsk("beta");                                                    // forge-beta runs; forge-e2e needs the owner
  writeRecord(record("plan-a", "build", BUILD, {}, [SESSION, "forge-beta"]));
  select("plan-a");
  select("plan-a", "forge-beta");
  writeLog("plan-a", [done("proposal", 1), done("review", 2), open("incorporate", 3)]);
  await openSession(page);
  await expect(strip(page)).toContainText("2 of 9 steps", { timeout: 15_000 });
  await expect(page.locator(".session-pipeline")).toHaveText("plan-a");
  await expect(page.locator(".session-pipeline")).toHaveAttribute("title", "Initiative plan-a");
  // (R3, U1/C2) In BOTH groups the visible text beside each bar names the selected initiative; the
  // Needs-you row's ask is on another slug (alpha · coding) and still shows the ask's own attribution.
  for (const group of ["needs", "running"]) {
    const row = page.locator(`.fi-row[data-group="${group}"]`);
    const identity = row.locator(".fi-row-meta > .fi-initiative");
    await expect(identity.locator(":scope > .fi-initiative-name")).toHaveText("plan-a");
    await expect(identity.locator(":scope > .initiative-mini")).toContainText("2 of 9");
    expect(await identity.evaluate((el) => Array.from(el.children).map((c) => c.className)))
      .toEqual(["fi-initiative-name", "initiative-mini"]);
    expect(await identity.evaluate((el) => (el as HTMLElement).innerText.replace(/\s+/g, " ").trim()))
      .toMatch(/^plan-a ?2 of 9$/);
    await expect(identity.locator(".fi-initiative-name")).toBeVisible();
    await row.screenshot({ path: test.info().outputPath(`C2-inbox-${group}.png`) });
  }
  await expect(page.locator('.fi-row[data-group="needs"] .fi-status')).toContainText("alpha · coding");
  await expect(page.locator('.fi-row[data-group="needs"] .fi-status')).not.toContainText("plan-a");
  await expect(page.getByRole("button", { name: /^forge-e2e .* · initiative plan-a \(Initiative plan-a\): 2 of 9 steps$/ })).toBeVisible();
  await expandDiagnostics(page);
  await expect(page.locator(".initiative-detail")).toContainText("Initiative plan-a · 2 of 9 steps");
  await expect(detailsMini(page).locator(".initiative-seg")).toHaveCount(9);
  await shot(page, "C1-every-surface");
});

test("C4: one more completed item advances the bar on the next poll; the measured share equals the count everywhere", async ({ page }) => {
  writeRecord(record("plan-b", "build", BUILD));
  select("plan-b");
  writeLog("plan-b", [done("proposal", 1), done("review", 2)]);
  await openSession(page);
  await expect(strip(page)).toContainText("2 of 9 steps", { timeout: 15_000 });
  await expandDiagnostics(page);
  for (const bar of [stripBar(page), rowMini(page, SESSION), detailsMini(page)]) await expectShare(bar, 2, 9);
  writeLog("plan-b", [done("proposal", 1), done("review", 2), done("incorporate", 3)]);
  await expect(strip(page)).toContainText("3 of 9 steps", { timeout: 15_000 });
  for (const bar of [stripBar(page), rowMini(page, SESSION), detailsMini(page)]) await expectShare(bar, 3, 9);
  await expect(stripBar(page)).toHaveAttribute("aria-valuenow", "3");
  await expect(stripBar(page)).toHaveAttribute("aria-valuemax", "9");
  await shot(page, "C4-advances");
});

test("C3: every stage done and no PR is not full; an open PR changes nothing; a merged PR is full — also on a quick fix", async ({ page }) => {
  const stages = ["proposal", "review", "incorporate", "implementation", "impl-review", "coding", "qa"];
  const rows = [...stages.map((s, n) => done(s, n + 1)), done("verify", 9, "CLEAR")];
  const pr = (state: string) => ({ repo: "o/r", number: 41, url: "https://github.com/o/r/pull/41", state, recorded_at: ts(20) });
  writeRecord(record("plan-c", "build", BUILD));
  select("plan-c");
  writeLog("plan-c", rows);
  await openSession(page);
  await expect(strip(page)).toContainText("8 of 9 steps · Ready for PR", { timeout: 15_000 });
  await expectShare(stripBar(page), 8, 9);
  await shot(page, "C3-ready-for-pr");
  writeRecord(record("plan-c", "build", BUILD, { prs: [pr("open")] }));
  await expect(strip(page)).toContainText("PR #41 open", { timeout: 15_000 });
  await expectShare(stripBar(page), 8, 9);
  writeRecord(record("plan-c", "build", BUILD, { prs: [pr("merged")] }));
  await expect(strip(page)).toContainText("9 of 9 steps · PR #41 merged", { timeout: 15_000 });
  await expectShare(stripBar(page), 9, 9);
  await shot(page, "C3-merged-full");
  // The quick fix: four skipped steps take no width; 2 of 3, then full at the merge.
  writeRecord(record("qf", "fix", QUICK_FIX, { attempts: [{ run_id: RUN, log_index: 1, stage: "fix-qa", row_timestamp: ts(2), verdict: "PASS",
    manifest_sha256: null, captured_at: ts(3), row_fingerprint: rowFp(done("fix-qa", 2)) }] }));
  select("qf");
  writeLog("qf", [done("fix-code", 1), done("fix-qa", 2)]);
  await expect(strip(page)).toContainText("2 of 3 steps · 4 skipped · Ready for PR", { timeout: 15_000 });
  await expectShare(stripBar(page), 2, 3);
  await expectShare(rowMini(page, SESSION), 2, 3);
  writeRecord(record("qf", "fix", QUICK_FIX, { prs: [pr("merged")], attempts: [{ run_id: RUN, log_index: 1, stage: "fix-qa", row_timestamp: ts(2),
    verdict: "PASS", manifest_sha256: null, captured_at: ts(3), row_fingerprint: rowFp(done("fix-qa", 2)) }] }));
  await expect(strip(page)).toContainText("3 of 3 steps", { timeout: 15_000 });
  await expectShare(stripBar(page), 3, 3);
  await expectShare(rowMini(page, SESSION), 3, 3);
  await shot(page, "C3-quick-fix-full");
});

test("C2: a newly selected initiative shows its own bar; a sibling's start and dispatch and a side dispatch leave it", async ({ page }) => {
  writeRecord(record("plan-d", "build", BUILD));
  select("plan-d");
  writeLog("plan-d", [done("proposal", 1)]);
  await openSession(page);
  await expect(strip(page)).toContainText("Initiative plan-d", { timeout: 15_000 });
  await expect(strip(page)).toContainText("1 of 9 steps");
  // `start --select` of a second initiative: its own record, its own selection, nothing carried over.
  writeRecord(record("plan-e", "adhoc", [{ id: "t1", title: "One" }, { id: "pr", title: "Pull request", kind: "pr" }]));
  select("plan-e");
  await expect(strip(page)).toContainText("Initiative plan-e", { timeout: 15_000 });
  await expect(strip(page)).toContainText("0 of 2 steps");
  await shot(page, "C2-new-initiative");
  // The selected initiative's -fix sibling is started (no --select) and dispatched: no selection change.
  writeRecord(record("plan-e-fix", "fix", QUICK_FIX));
  writeLog("plan-e-fix", [open("fix-code", 5)]);
  // A side dispatch on a third, planned slug.
  writeRecord(record("side", "adhoc", [{ id: "s1", title: "Side", stages: ["adhoc"] }, { id: "pr", title: "Pull request", kind: "pr" }]));
  writeLog("side", [open("adhoc", 6)]);
  await page.waitForTimeout(4500);                                    // two polls
  await expect(strip(page)).toContainText("Initiative plan-e");
  await expect(strip(page)).toContainText("0 of 2 steps");
  await shot(page, "C2-sibling-and-side-unchanged");
});

test("C5: a local ad hoc item with a three-task plan and no log shows a four-segment bar", async ({ page }) => {
  writeRecord(record("adhoc-item", "adhoc", [{ id: "t1", title: "Write it", done_at: ts(1) }, { id: "t2", title: "Test it" },
    { id: "t3", title: "Ship it" }, { id: "pr", title: "Pull request", kind: "pr" }]));
  select("adhoc-item");
  await openSession(page);
  await expect(strip(page)).toContainText("1 of 4 steps · Test it", { timeout: 15_000 });
  await expectShare(stripBar(page), 1, 4);
  await shot(page, "C5-adhoc-four-segments");
});

test("C6: a corrupt record or a stale-incarnation selection removes the bar and count from every surface and says why", async ({ page }) => {
  writeRecord(record("plan-f", "build", BUILD));
  select("plan-f");
  await openSession(page);
  await expect(strip(page)).toBeVisible({ timeout: 15_000 });
  // The context meters arrive on their own poll (pane context is read separately): wait for them before
  // counting. The R2 draft counted at once, raced that read and failed on its own tree too (Round 4, F11).
  await expect(page.locator(".context-disclosure")).toHaveCount(1, { timeout: 15_000 });
  const meters = 1;
  writeFixtureFile(".dev/initiatives/plan-f.yml", "schema: [broken\n");
  await expect(page.getByRole("progressbar")).toHaveCount(0, { timeout: 15_000 });
  await expect(page.locator(".initiative-mini")).toHaveCount(0);
  await expandDiagnostics(page);
  await expect(page.locator(".initiative-detail")).toHaveCount(0);
  await expect(page.locator(".details-panel")).toContainText(".dev/initiatives/plan-f.yml");
  await expect(page.locator(".details-panel")).toContainText("YAML parse failed");
  await expect(page.locator(".context-disclosure")).toHaveCount(meters);   // context meters unchanged (R7)
  await shot(page, "C6-corrupt-record");
  writeRecord(record("plan-f", "build", BUILD));
  select("plan-f", SESSION, "1600000000");
  await expect(page.locator(".details-panel")).toContainText("earlier session incarnation", { timeout: 15_000 });
  await expect(page.getByRole("progressbar")).toHaveCount(0);
  await expect(page.locator(".initiative-mini")).toHaveCount(0);
  await shot(page, "C6-stale-selection");
});

test("C6: a valid selection and record over an unreadable slug log shows no bar or count and names the log", async ({ page }) => {
  // Round 5 B3: the record and selection stay valid; only the LOG is unusable evidence (a row that is
  // not a mapping). The bridge's reader refuses the same log, so the plan check and the bar agree.
  writeRecord(record("plan-l", "build", BUILD));
  select("plan-l");
  writeLog("plan-l", [done("proposal", 1)]);
  await openSession(page);
  await expect(strip(page)).toBeVisible({ timeout: 15_000 });
  await expect(page.locator(".context-disclosure")).toHaveCount(1, { timeout: 15_000 });
  writeFixtureFile(".dev/proposals/plan-l/forge-log.yml", { pipeline: "plan-l", entries: [done("proposal", 1), "not a row"] });
  await expect(page.getByRole("progressbar")).toHaveCount(0, { timeout: 15_000 });
  await expect(page.locator(".initiative-mini")).toHaveCount(0);
  await expect(page.getByText(/\d+ of \d+ steps/)).toHaveCount(0);
  await expandDiagnostics(page);
  await expect(page.locator(".initiative-detail")).toHaveCount(0);
  await expect(page.locator(".details-panel")).toContainText(".dev/proposals/plan-l/forge-log.yml");
  await expect(page.locator(".details-panel")).toContainText("entry 1 is not a mapping");
  await expect(page.locator(".context-disclosure")).toHaveCount(1);       // context meters unchanged (R7)
  await shot(page, "C6-unreadable-log");
});

test("C7 via C4: ticked tasks show as ticks and words; the filled share does not move", async ({ page }) => {
  const steps = BUILD.map((s) => (s.id === "coding" ? { ...s, tasks: [{ id: "g1", title: "One", done_at: ts(9) },
    { id: "g2", title: "Two", done_at: ts(9) }, { id: "g3", title: "Three", done_at: null }] } : s));
  writeRecord(record("plan-g", "build", steps));
  select("plan-g");
  writeLog("plan-g", [...["proposal", "review", "incorporate", "implementation", "impl-review"].map((s, n) => done(s, n + 1)),
    open("coding", 8)]);
  await openSession(page);
  await expect(strip(page)).toContainText("Coding · 2 of 3 commit groups done", { timeout: 15_000 });
  await expect(strip(page).locator(".initiative-tick")).toHaveCount(3);
  await expect(strip(page).locator(".initiative-tick[data-done]")).toHaveCount(2);
  await expectShare(stripBar(page), 5, 9);
  await shot(page, "C7-ticks");
});

test("small window: with the End panel open a long title stays one ellipsised line and nothing scrolls sideways", async ({ page }) => {
  await page.setViewportSize({ width: 760, height: 640 });
  writeRecord(record("plan-h", "build", BUILD, { title: "An initiative whose title is far too long to fit on one line of a small window" }));
  select("plan-h");
  await openSession(page);
  await (await sessionActions(page)).getByRole("button", { name: "End session", exact: true }).click();
  const title = strip(page).locator(".initiative-title");
  await expect(title).toBeVisible({ timeout: 15_000 });
  const [scroll, client, height] = await title.evaluate((el) => [el.scrollWidth, el.clientWidth, el.getBoundingClientRect().height]);
  expect(scroll).toBeGreaterThan(client);                              // ellipsised, not wrapped
  expect(height).toBeLessThan(24);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await shot(page, "small-window");
});

test("cc-progress-bar-settles F3: a settled run shows one count, no in-progress segment and its gap on every surface", async ({ page }) => {
  // A merged build whose Verify ran but never passed (C4: one short, the gap named), then a closed and
  // merged quick fix whose fix-qa never ran (derived skip: full). Header strip, the rail mini bar in BOTH
  // inbox groups and the Details mini bar show the same count; nothing is drawn as in progress.
  const state = JSON.parse(readFileSync(resolve(FIXTURE, "fixture-state.json"), "utf8"));
  fixtureCli("seed-session", "--root", state.sessions[0].root, "--name", "forge-beta");
  removeAsk("beta");
  const stages = ["proposal", "review", "incorporate", "implementation", "impl-review", "coding", "qa"];
  const merged = { repo: "o/r", number: 58, url: "https://github.com/o/r/pull/58", state: "merged", recorded_at: ts(20) };
  writeRecord(record("plan-s", "build", BUILD, { prs: [merged] }, [SESSION, "forge-beta"]));
  select("plan-s");
  select("plan-s", "forge-beta");
  writeLog("plan-s", [...stages.map((s, n) => done(s, n + 1)), done("verify", 9, "ISSUES_REMAIN")]);
  await openSession(page);
  await expect(strip(page)).toContainText("8 of 9 steps · PR #58 merged · no completion recorded: Verify", { timeout: 15_000 });
  await expect(strip(page).locator("[data-current]")).toHaveCount(0);
  await expect(strip(page).locator('.initiative-seg[data-state="unrecorded"]')).toHaveAttribute("title", "Verify — no completion recorded");
  await expectShare(stripBar(page), 8, 9);
  for (const group of ["needs", "running"]) {
    const mini = page.locator(`.fi-row[data-group="${group}"] .fi-row-meta > .fi-initiative > .initiative-mini`);
    await expect(mini).toContainText("8 of 9");
    await expect(mini.locator("[data-current]")).toHaveCount(0);
    await expectShare(mini.locator(".initiative-bar"), 8, 9);
  }
  await expandDiagnostics(page);
  await expect(page.locator(".initiative-detail")).toContainText("8 of 9 steps");
  await expect(detailsMini(page).locator("[data-current]")).toHaveCount(0);
  await expectShare(detailsMini(page), 8, 9);
  await shot(page, "settled-named-gap");
  writeRecord(record("qf-s", "fix", QUICK_FIX, { status: "closed", closed_reason: "merged", prs: [merged] }, [SESSION, "forge-beta"]));
  select("qf-s");
  writeLog("qf-s", [done("fix-code", 1)]);
  await expect(strip(page)).toContainText("2 of 2 steps · 5 skipped · PR #58 merged", { timeout: 15_000 });
  await expect(strip(page).locator("[data-current]")).toHaveCount(0);
  await expectShare(stripBar(page), 2, 2);
  await expectShare(rowMini(page, SESSION), 2, 2);
  await expect(strip(page)).toHaveAttribute("title", /Fix QA — not run in this initiative before the PR merged/);
  await shot(page, "settled-derived-skip");
});
