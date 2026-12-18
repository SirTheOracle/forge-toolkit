import { expect, test } from "@playwright/test";
import { dispatchCalls, fixtureCli, resetFixture } from "./helpers";

test.beforeEach(resetFixture);

test("conversation question, separate ask, plain delivery and verified Working", async ({ page }, info) => {
  await page.setViewportSize({width:1258,height:1105});
  await page.goto("/");
  await page.getByRole("button", { name: /^forge-e2e/ }).click();
  const fold = page.getByRole("button", { name: "Collapse Projects panel" });
  if (await fold.isVisible()) await fold.click();
  const conversation = page.locator(".conversation");
  const asks = page.locator(".question-tray");
  const status = page.getByRole("button",{name:/^Orchestrator activity/});
  await expect(asks.locator(".ask-snippet")).toHaveText("Choose a path for alpha");
  fixtureCli("turn-start", "--name", "forge-e2e", "--text", "Check verification");
  fixtureCli("turn-complete", "--name", "forge-e2e", "--text", "Which verification run should I inspect?");
  const asking = conversation.locator(".message.asking");
  await expect(asking.getByText("Which verification run should I inspect?", {exact:true})).toBeVisible({timeout:15000});
  await expect(asking.getByText("Orchestrator is asking",{exact:true})).toBeVisible();
  await expect(asks.getByRole("button",{name:"Answer",exact:true})).toBeVisible();
  expect(await conversation.evaluate(el => el.clientHeight)).toBeGreaterThanOrEqual(700);
  await page.screenshot({path:info.outputPath("question-with-separate-ask.png")});
  const operations: {action?:string; ask_key?:string}[] = [];
  page.on("request", r => {
    if (r.method() === "POST" && r.url().includes("/actions/")) {
      operations.push({action:r.url().split("/").at(-1),ask_key:r.postDataJSON()?.ask_key});
    }
  });
  await page.getByRole("textbox",{name:"message",exact:true}).fill("Inspect the last complete run");
  await page.getByRole("button",{name:"Send",exact:true}).click();
  await expect(conversation.getByText("reply: Inspect the last complete run")).toBeVisible({timeout:15000});
  await expect(asks.locator(".ask-snippet")).toHaveText("Choose a path for alpha");
  expect(operations).toEqual([{action:"message",ask_key:undefined}]);
  expect(dispatchCalls().at(-1)).not.toContain("--answers");
  fixtureCli("turn-start", "--name", "forge-e2e", "--text", "Review complete run");
  fixtureCli("tool-start", "--name", "forge-e2e", "--summary", "Inspecting recorded evidence");
  await expect(status).toHaveAttribute("data-state","working",{timeout:15000});
  await expect(status.getByText("Working",{exact:true})).toBeVisible();
  await expect(asks.locator(".ask-snippet")).toHaveText("Choose a path for alpha");
  await expect(conversation.getByText("Inspect the last complete run",{exact:true})).toBeVisible();
  await page.screenshot({path:info.outputPath("working-after-plain-delivery.png")});
});
