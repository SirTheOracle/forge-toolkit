import { expect, test } from "@playwright/test";
import { fixtureCli, resetFixture } from "./helpers";

test.beforeEach(resetFixture);

const prepPass = [
  "### Prep Pass settings",
  "",
  "| Setting | Value | ActiveCampaign name |",
  "|---|---|---|",
  "| Automation | 31 | GoParentai Prep Pass |",
  "| Paid tag | 27 | GPA – Prep Pass Active |",
  "| Pass-end field | 9 | Prep Pass end date (a Date field) |",
  "| Reminder field | 8 | Prep Pass reminder |",
  "| Title field | 7 | Workshop title |",
  "| Adopt legacy-automation buyers | Off | |",
  "| Prep Pass active | On | |",
  "",
  "Do you want to update the settings for earlier buyers yourself?",
].join("\n");

const columns = Array.from({ length: 9 }, (_, index) => `Column ${index + 1}`);
const row = (cells: string[]) => `| ${cells.join(" | ")} |`;
const wide = [
  row(columns),
  row(columns.map(() => "---")),
  row(["verify", "0", "2026-12-17", "pending", "task", "claude-opus", "a".repeat(96), "/tmp/inert", "https://cell.test"]),
].join("\n");

for (const [theme, width] of [["light", 1258], ["dark", 320]] as const) {
  test(`message tables preserve content and own their overflow in ${theme} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 1105 });
    await page.emulateMedia({ colorScheme: theme });
    await page.goto("/");
    await page.getByRole("button", { name: /^forge-e2e/ }).click();

    const linkChecks: string[] = [];
    page.on("request", (request) => {
      if (request.url().endsWith("/links/check")) linkChecks.push(request.postData() ?? "");
    });
    fixtureCli("turn-start", "--name", "forge-e2e", "--text", "Show the settings");
    fixtureCli("turn-complete", "--name", "forge-e2e", "--text", prepPass);
    const transcript = page.locator(".transcript-list");
    const prep = transcript.getByRole("table").filter({ has: page.getByRole("columnheader", { name: "Setting" }) });
    await expect(prep.locator('thead th[scope="col"]')).toHaveCount(3);
    await expect(prep.locator("tbody tr")).toHaveCount(7);
    await expect(prep.getByRole("cell")).toHaveCount(21);
    await expect(prep.locator("tbody td:empty")).toHaveCount(2);
    await expect(transcript.getByText("Prep Pass settings", { exact: true })).toBeVisible();
    await expect(transcript.getByText("Do you want to update the settings for earlier buyers yourself?")).toBeVisible();
    await expect(prep.getByText("Do you want to update the settings for earlier buyers yourself?")).toHaveCount(0);

    fixtureCli("turn-start", "--name", "forge-e2e", "--text", "Show the long record");
    fixtureCli("turn-complete", "--name", "forge-e2e", "--text", `Wide result:\n\n${wide}\n\nSee /tmp/nonexistent-prose-target.`);
    const region = transcript.getByRole("region", { name: "Message table" }).filter({
      has: page.getByRole("columnheader", { name: "Column 9" }),
    });
    await expect(region.getByRole("cell", { name: "https://cell.test" })).toBeVisible();
    await expect(region.getByRole("button")).toHaveCount(0);
    await expect.poll(() => linkChecks.join("\n")).toContain("/tmp/nonexistent-prose-target");
    expect(linkChecks.join("\n")).not.toContain("/tmp/inert");
    await region.focus();
    await expect(region).toBeFocused();
    if (width === 320) {
      expect(await region.evaluate((el) => el.scrollWidth > el.clientWidth)).toBe(true);
      await page.keyboard.press("ArrowRight");
      await expect.poll(() => region.evaluate((el) => el.scrollLeft)).toBeGreaterThan(0);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 1);
    await page.screenshot({ path: info.outputPath(`message-table-${theme}-${width}.png`), fullPage: true });
    await page.locator(".composer-dock").scrollIntoViewIfNeeded();
    await expect(page.getByRole("textbox", { name: "message", exact: true })).toBeInViewport();
  });
}
