import { execFileSync } from "node:child_process";
import { readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
export const FIXTURE = resolve(here, "..", ".e2e-checkout");

/** Every stub invocation, as tab-separated argv. Proves what the backend really ran. */
export function stubLines(): string[][] {
  try {
    return readFileSync(resolve(FIXTURE, "stub.log"), "utf8")
      .split("\n")
      .filter(Boolean)
      .map((line) => line.split("\t"));
  } catch {
    return [];
  }
}

export function boardCalls(): number {
  return stubLines().filter((parts) => parts[0] === "forge" && parts[1] === "board").length;
}

export function dispatchCalls(): string[][] {
  return stubLines().filter((parts) => parts[0] === "forge" && parts[1] === "dispatch");
}

/** Reset only the self-contained checkout; never invokes real Forge or tmux.
 * All seeded records prove owner through session+incarnation; seed ID is assigned
 * before creating records. Wait for publication so no action uses the old handle. */
async function reset(empty: boolean) {
  const { execFileSync } = await import("node:child_process");
  const { mkdirSync, rmSync, writeFileSync } = await import("node:fs");
  writeFileSync(resolve(FIXTURE,"fixture-state.json"),JSON.stringify({sessions:[], next_id:"$"+String(Date.now())}));
  const dev=resolve(FIXTURE,"fixture/.dev");
  rmSync(dev,{recursive:true,force:true});
  // Projects and launch worktrees from an earlier spec: remove the saved entries through the API
  // (the only writer of the projects file) and the fixture's worktrees on disk.
  const api=`http://127.0.0.1:${process.env.FORGE_WEB_E2E_PORT ?? "8799"}`;
  const current=await (await fetch(`${api}/api/fleet`)).json();
  for (const project of current.projects?.items ?? []) await fetch(`${api}/api/projects/${project.id}`,{method:"DELETE"});
  rmSync(resolve(FIXTURE,"fixture/.forge-worktrees"),{recursive:true,force:true});
  rmSync(resolve(FIXTURE,"fixture/.git/worktrees"),{recursive:true,force:true});
  for(const dir of ["attention/payloads","attention/archive","forge-tmp/callbacks"]) mkdirSync(resolve(dev,dir),{recursive:true});
  if (!empty) execFileSync(resolve(FIXTURE,"venv/bin/python3"),[resolve(FIXTURE,"bin/forge"),"spawn","--root",resolve(FIXTURE,"fixture"),"--name","forge-e2e"],{stdio:"pipe"});
  const state=JSON.parse(readFileSync(resolve(FIXTURE,"fixture-state.json"),"utf8"));
  const expected=state.sessions[0]?.id;
  const deadline=Date.now()+20000;
  while (Date.now()<deadline) {
    const response=await fetch(`http://127.0.0.1:${process.env.FORGE_WEB_E2E_PORT ?? "8799"}/api/fleet`);
    const fleet=await response.json();
    if (fleet.tmux_state === "ok" && (empty ? fleet.sessions.length===0 : fleet.sessions.some((s: {identity: {session_id: string}})=>s.identity.session_id===expected))) return;
    await new Promise(resolve=>setTimeout(resolve,100));
  }
  throw new Error("Fixture collector did not publish reset incarnation");
}
export async function resetFixture() { await reset(false); }
export async function resetEmptyFixture() { await reset(true); }

type Page = import("@playwright/test").Page;
const DIAGNOSTICS = "Details";
/** Idempotent: opens Details only if it is closed. */
export async function expandDiagnostics(page: Page) {
  const toggle = page.getByRole("button", { name: DIAGNOSTICS, exact: true });
  if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
  await (await import("@playwright/test")).expect(toggle).toHaveAttribute("aria-expanded", "true");
}
export async function collapseDiagnostics(page: Page) {
  const toggle = page.getByRole("button", { name: DIAGNOSTICS, exact: true });
  if ((await toggle.getAttribute("aria-expanded")) === "true") await toggle.click();
  await (await import("@playwright/test")).expect(toggle).toHaveAttribute("aria-expanded", "false");
}
/** Delete a session's standing ask; the collector drops a cached ask whose file is gone. */
export function removeAsk(slug: string) {
  rmSync(resolve(FIXTURE, "fixture/.dev/attention", `ask-${slug}.json`));        // throws on a wrong path
}
/** Choose to answer an ask explicitly in the reply box (the default target is a plain message). */
export async function answerAsk(page: Page, askId: string) {
  await page.getByRole("button", { name: `Answer ${askId} instead` }).click();
  await (await import("@playwright/test")).expect(page.getByText(`Answering ${askId}`)).toBeVisible();
}
/** Add the fixture repository as a project through the rail's Add project and the shared editor
 * in Manage projects, by clicks only (C8): the folder browser opens at the fixture HOME, so Up
 * lands in the checkout that holds `fixture/`. Closes the dialog again. */
export async function addFixtureProject(page: Page) {
  const { expect } = await import("@playwright/test");
  await page.getByRole("navigation", { name: "Projects" }).getByRole("button", { name: "Add project" }).click();
  const manager = page.getByRole("dialog", { name: "Manage projects" });
  await manager.getByRole("button", { name: "Up", exact: true }).click();
  await manager.getByRole("list", { name: "Subfolders" }).getByRole("button", { name: /^fixture/ }).click();
  await expect(manager.locator(".picker-path")).toHaveText(realpathSync(resolve(FIXTURE, "fixture")));
  await manager.getByRole("button", { name: "Use this folder" }).click();
  await expect(manager.getByLabel("Project name")).toHaveValue("fixture");
  await manager.getByRole("button", { name: "Create project" }).click();
  await expect(manager.getByText("Project created.")).toBeVisible();
  await manager.getByRole("button", { name: "Close Manage projects" }).click();
  await expect(page.getByRole("navigation", { name: "Projects" }).getByRole("button", { name: "Show only fixture" })).toBeVisible();
}
/** Run the fixture CLI (never real Forge or tmux). */
export function fixtureCli(...args: string[]) {
  return execFileSync(resolve(FIXTURE, "venv/bin/python3"), [resolve(FIXTURE, "bin/cli.py"), ...args], { stdio: "pipe" }).toString();
}
/** Merge keys into the fixture state (same as acceptance.spec's alter()). */
export function alterFixture(change: Record<string, unknown>) {
  const path = resolve(FIXTURE, "fixture-state.json");
  writeFileSync(path, JSON.stringify({ ...JSON.parse(readFileSync(path, "utf8")), ...change }));
}