import { revealDelivery, pausePipeline } from "./helpers";
import { resetFixture } from "./helpers";
import { expect, test } from "@playwright/test";
test.beforeEach(resetFixture);
import { dispatchCalls, expandDiagnostics } from "./helpers";

test("pause sends the fixed literal phrase with no pointer, and says REQUESTED",
  async ({ page }) => {
    await page.goto("/");
    await page.getByRole("button", { name: /^forge-e2e/ }).click();
    const before = dispatchCalls().length;
    await expect(page.getByRole("button", { name: "Details", exact: true })).toHaveAttribute("aria-expanded", "false");
    await pausePipeline(page);     // in the header
    await expect(page.getByText(/Pause REQUESTED/)).toBeVisible();

    const argv = dispatchCalls()[before];
    expect(argv[argv.length - 1]).toBe("forge-pause");
    expect(argv).not.toContain("--pointer");
  });

test("resume goes through the composer; there is no Resume or Skip control anywhere",
  async ({ page }) => {
    await page.goto("/");
    await page.getByRole("button", { name: /^forge-e2e/ }).click();
    await expandDiagnostics(page);                     // prove absence INSIDE the disclosure too
    await expect(page.getByRole("button", { name: /^Resume$/ })).toHaveCount(0);
    await expect(page.getByRole("button", { name: /Skip/i })).toHaveCount(0);

    const before = dispatchCalls().length;
    await page.getByRole("button", { name: /Insert forge-resume/ }).click();    // inside Details
    await expect(page.getByLabel("message")).toHaveValue("forge-resume");
    await expect(page.getByLabel("message")).toBeFocused();
    await page.getByRole("button", { name: "Send" }).click();
    await revealDelivery(page);
    await expect(page.getByText(/Delivered to pane 0/)).toBeVisible();

    const argv = dispatchCalls()[before];
    expect(argv[argv.length - 1]).toBe("forge-resume");
    expect(argv).not.toContain("--answers");                                     // a plain message
  });

test("stop is a request and says so", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: /^forge-e2e/ }).click();
  await expandDiagnostics(page);
  // The Control card's help (ActionCards) says Stop and Pause leave the session open; the
  // receipt still carries the backend's unchanged "does not kill tmux" sentence (C11).
  await expect(page.getByText(/Neither closes tmux/)).toBeVisible();
  await page.getByRole("button", { name: "Request stop for forge-e2e" }).click();     // on the selected row
  await expect(page.getByText(/Stop REQUESTED/)).toBeVisible();
  await expect(page.getByText(/does not kill tmux or any running worker/)).toBeVisible();
});