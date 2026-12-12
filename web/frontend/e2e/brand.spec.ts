import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { resetFixture } from "./helpers";
test.beforeEach(resetFixture);
// command-center-logo: the mark beside the product name, per theme, sharp at 2x, and the brand
// row holding its line at the narrow width with both rails collapsed.
test.use({ deviceScaleFactor: 2 });

const brand = (page: Page) => page.locator(".fi-brand");
const mark = (page: Page) => page.locator(".fi-brand > .fi-mark");
const art = (page: Page) => mark(page).evaluate((el) => getComputedStyle(el).backgroundImage);

for (const scheme of ["dark", "light"] as const) {
  test(`the ${scheme} theme shows its own mark beside Forge Command Center, 24px and centred on the name`, async ({ page }, info) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");
    await expect(brand(page)).toHaveText("Forge Command Center");
    await expect(mark(page)).toBeVisible();
    await expect(mark(page)).toHaveAttribute("aria-hidden", "true");
    expect(await art(page)).toMatch(new RegExp(`/assets/forge-mark-${scheme}-[^/]+\\.svg`));
    const box = (await mark(page).boundingBox())!;
    const row = (await brand(page).boundingBox())!;
    expect([box.width, box.height]).toEqual([24, 24]);
    expect(Math.abs(box.y + box.height / 2 - (row.y + row.height / 2))).toBeLessThanOrEqual(1);
    expect((await page.locator(".fi-top").boundingBox())!.height).toBe(55);       // desktop header row height unchanged (baseline 55px)
    // the art decodes and paints the mark's orange (a malformed SVG still serves 200 and computes a url)
    const orange = await page.evaluate((url) => new Promise<number>((done, fail) => {
      const img = new Image();
      img.onerror = () => fail(new Error(`art did not decode: ${url}`));
      img.onload = () => {
        const canvas = document.createElement("canvas"); canvas.width = 48; canvas.height = 48;
        const ctx = canvas.getContext("2d")!; ctx.drawImage(img, 0, 0, 48, 48);
        const px = ctx.getImageData(0, 0, 48, 48).data; let n = 0;
        for (let i = 0; i < px.length; i += 4) if (px[i + 3]! > 200 && px[i]! > 200 && px[i + 1]! > 60 && px[i + 1]! < 190 && px[i + 2]! < 80) n++;
        done(n);
      };
      img.src = url;
    }), (await art(page)).replace(/^url\("?|"?\)$/g, ""));
    expect(orange).toBeGreaterThan(40);
    await page.locator(".fi-top").screenshot({ path: info.outputPath(`brand-${scheme}-2x.png`) });
  });
}

test("the explicit theme choice switches the mark with the theme", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");
  expect(await art(page)).toContain("forge-mark-light");
  await page.getByRole("button", { name: "Dark theme" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  expect(await art(page)).toContain("forge-mark-dark");
});

test("the page has a PNG favicon", async ({ page }) => {
  await page.goto("/");
  const href = await page.locator('link[rel="icon"]').getAttribute("href");
  expect(href).toMatch(/^data:image\/png;base64,/);
  const size = await page.evaluate((src) => new Promise<number[]>((done, fail) => {
    const img = new Image(); img.onload = () => done([img.naturalWidth, img.naturalHeight]); img.onerror = fail; img.src = src;
  }), href!);
  expect(size).toEqual([32, 32]);
});

for (const scheme of ["dark", "light"] as const) {
  test(`at 390px with both rails collapsed the ${scheme} brand row stays on one line and inside the header`, async ({ page }, info) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/");
    await page.getByRole("button", { name: "Collapse Projects panel" }).click();
    await page.getByRole("button", { name: "Collapse Sessions panel" }).click();
    await expect(page.getByRole("button", { name: "Expand Sessions panel" })).toBeVisible();
    const row = (await brand(page).boundingBox())!;
    const box = (await mark(page).boundingBox())!;
    expect(row.height).toBeLessThanOrEqual(26);                                   // one line: 24px mark, no wrap
    expect(row.x).toBeGreaterThanOrEqual(0);
    expect(row.x + row.width).toBeLessThanOrEqual(390);
    expect([box.width, box.height]).toEqual([24, 24]);                            // not squeezed by flex
    const header = await page.locator(".fi-top").evaluate((el) => ({ scroll: el.scrollWidth, client: el.clientWidth }));
    expect(header.scroll).toBeLessThanOrEqual(header.client);                      // nothing pushed out
    expect((await page.locator(".fi-top").boundingBox())!.height).toBeLessThanOrEqual(125); // baseline 123px + 2px (24px mark on a 22px line)
    await page.locator(".fi-top").screenshot({ path: info.outputPath(`brand-${scheme}-390-collapsed-2x.png`) });
  });
}
