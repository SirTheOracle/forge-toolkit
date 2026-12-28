import { revealDelivery, pausePipeline } from "./helpers";
import { test, expect } from "@playwright/test";
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { FIXTURE, addFixtureProject, answerAsk, answerBox, collapseDiagnostics, dispatchCalls, expandDiagnostics, fixtureCli, resetEmptyFixture } from "./helpers";
test.beforeEach(resetEmptyFixture);
function alter(change: Record<string, unknown>) {
  const path=resolve(FIXTURE,"fixture-state.json");
  writeFileSync(path, JSON.stringify({...JSON.parse(readFileSync(path,"utf8")),...change}));
}
test("empty fleet through spawn, answer, park/resolve, scoped ack, failures and recreation", async ({ page }) => {
  test.setTimeout(100_000);
  await page.goto("/");
  await expect(page.getByText("No live Forge sessions.")).toBeVisible();
  await expect(page.getByText("Add a project first.")).toBeVisible();          // a session needs a project (C3)
  await addFixtureProject(page);
  // A terminal-started session at the project root joins the project without being registered.
  fixtureCli("spawn","--root",resolve(FIXTURE,"fixture"),"--name","forge-e2e");
  await expect(page.getByRole("button",{name:/^forge-e2e.*alpha/})).toBeVisible({timeout:15_000});
  await expect(page.getByRole("button",{name:/^forge-e2e.*alpha/}).locator(".row-project")).toHaveText("fixture");
  await expect(page.getByRole("button",{name:"Show only fixture"})).toHaveText(/fixture\s*1$/);
  await page.getByRole("button",{name:/^forge-e2e.*alpha/}).click();
  await expandDiagnostics(page);
  await expect(page.getByRole("heading",{name:"Stage facts"})).toBeVisible();
  // A second start in the same project is a distinct session in its own worktree, never a reuse.
  await page.getByLabel("Spawn name").fill("forge-beta");
  await page.getByRole("button",{name:"Start session",exact:true}).click();
  await expect(page.getByText(/^Started forge-beta in a new worktree at .*\/\.forge-worktrees\/fixture-forge-beta\.$/)).toBeVisible({timeout:15_000});
  const stateBefore=JSON.parse(readFileSync(resolve(FIXTURE,"fixture-state.json"),"utf8"));
  expect(stateBefore.sessions).toHaveLength(2);
  expect(new Set(stateBefore.sessions.map((s: {root: string})=>s.root)).size).toBe(2);
  await expect(page.getByRole("button",{name:/^forge-beta.*beta/})).toBeVisible({timeout:15_000});
  await page.getByRole("button",{name:/^forge-e2e.*alpha/}).click();
  await expandDiagnostics(page);
  await expect(page.getByText("Build the alpha capability for operators.").last()).toBeVisible();
  await expect(page.getByText("beta needs input")).toHaveCount(0);
  await collapseDiagnostics(page);
  await answerAsk(page, "ask-alpha");                                        // explicit: the default is a plain message
  await answerBox(page).fill("take path A");
  await page.getByRole("button",{name:"Send answer",exact:true}).click();    // forge-beta still holds an ask: Send and next
  await expect(page.getByRole("button",{name:/^forge-beta.*beta/})).toHaveAttribute("aria-pressed","true",{timeout:15_000});
  await page.getByRole("button",{name:/^forge-e2e.*alpha/}).click();
  await revealDelivery(page);
  await expect(page.getByText(/Delivered to pane 0/)).toBeVisible();
  await expect(page.getByText("reply: take path A",{exact:true}).first()).toBeVisible({timeout:15_000});
  await expandDiagnostics(page);
  await page.getByLabel("note alpha/coding").fill("wait for operator");
  await page.getByRole("button",{name:"Park",exact:true}).click();
  await expect(page.getByRole("heading",{name:"Resolve parked · alpha/coding"})).toBeVisible({timeout:15_000});
  let releaseResolve!: () => void;
  const heldResolve = new Promise<void>((release) => { releaseResolve = release; });
  await page.route("**/actions/resolve", async (route) => {
    await heldResolve;
    await route.fallback();
  }, { times: 1 });
  try {
    await page.getByRole("button",{name:"Resolve",exact:true}).click();
    await collapseDiagnostics(page);
  } finally {
    releaseResolve();
  }
  const actions = page.getByRole("region", { name: "Actions", exact: true });
  await expect(actions).toBeFocused();
  await expect(actions.getByText("Resolved.",{exact:true})).toBeInViewport();
  await page.getByLabel("Ack scope").selectOption("root_basename");
  await expect(page.getByRole("button",{name:"Acknowledge fixture",exact:true})).toBeVisible();
  await expect(page.getByText(/Plus 1 matching condition/)).toBeVisible();
  await page.getByRole("button",{name:"Acknowledge fixture",exact:true}).click();
  await expect(page.getByText(/acked: NEEDS-ASK/)).toBeVisible();
  await pausePipeline(page);
  await expect(page.getByText(/Pause REQUESTED/)).toBeVisible();
  await page.getByLabel("message").fill("forge-resume");
  const before=dispatchCalls().length;
  let lost=false;
  await page.route("**/actions/message", async route=> {
    if (!lost) { lost=true; await route.fetch(); await route.abort(); }
    else await route.continue();
  });
  await page.getByRole("button",{name:"Send and next",exact:true}).click();  // the POST is lost: nothing advances
  await expect(page.getByRole("button",{name:"Reconcile same request"})).toBeVisible();
  await page.getByRole("button",{name:/^forge-beta.*beta/}).click();
  await expect(page.getByText(/Response lost/)).toHaveCount(0);
  await page.getByRole("button",{name:/^forge-e2e.*alpha/}).click();
  await page.getByRole("button",{name:"Reconcile same request"}).click();
  await revealDelivery(page);
  await expect(page.getByText(/Delivered to pane 0/)).toBeVisible();
  expect(dispatchCalls().length).toBe(before+1);
  alter({tmux_fail:true,board_busy:true});
  await expect(page.getByText(/tmux unavailable; retained fleet is stale/)).toBeVisible({timeout:15_000});
  await expect(page.getByRole("button",{name:/^forge-e2e.*alpha/})).toBeVisible();
  await expect(page.locator(".fi-board",{hasText:"Board busy"})).toBeVisible({timeout:20_000});
  alter({tmux_fail:false,board_busy:false});
  const state=JSON.parse(readFileSync(resolve(FIXTURE,"fixture-state.json"),"utf8"));
  state.sessions[0].id="$99";state.sessions[0].created=2000000000;alter({sessions:state.sessions});
  await expect(page.locator('button.session[title*="$99"]')).toBeVisible({timeout:15_000});
  await page.locator('button.session[title*="$99"]').click();
  await expect(page.getByText("reply: take path A",{exact:true})).toHaveCount(0);
  await expect(page.getByText("reply: forge-resume",{exact:true})).toHaveCount(0);
});