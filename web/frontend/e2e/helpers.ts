import { execFileSync } from "node:child_process";
import { readFileSync, rmSync, writeFileSync } from "node:fs";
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
/** Run the fixture CLI (never real Forge or tmux). */
export function fixtureCli(...args: string[]) {
  return execFileSync(resolve(FIXTURE, "venv/bin/python3"), [resolve(FIXTURE, "bin/cli.py"), ...args], { stdio: "pipe" }).toString();
}
/** Merge keys into the fixture state (same as acceptance.spec's alter()). */
export function alterFixture(change: Record<string, unknown>) {
  const path = resolve(FIXTURE, "fixture-state.json");
  writeFileSync(path, JSON.stringify({ ...JSON.parse(readFileSync(path, "utf8")), ...change }));
}