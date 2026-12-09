import { beforeEach, describe, expect, it } from "vitest";
import { makeCard, makeFleet } from "./test-fixtures";
import type { FleetSnapshot, ProjectView, SessionCard } from "./types";
import {
  NO_PROJECT, PANELS_KEY, SCOPE_KEY, TESTS_KEY, UNASSIGNED_TESTS, inScope, loadPanels, loadScope, loadTests, memberships,
  normalizeScope, projectCounts, reconcileScope, reconcileTests, savePanels, saveScope, saveTests, withDisclosedTests,
} from "./scope";

const project = (id: string, members: string[]): ProjectView => ({ id, name: id, directory: `/${id}`, origin: "user",
  members: members.map((session_key) => ({ session_key, location: "root" as const, source: "repo" as const })), launchable: true, launch_blocker: "" });
const test = (key: string): SessionCard => { const c = makeCard(key); return { ...c, identity: { ...c.identity, ephemeral: true } }; };

function world(state: FleetSnapshot["projects"]["state"] = "ok"): FleetSnapshot {
  return makeFleet([makeCard("a"), makeCard("b"), makeCard("loose"), test("t1"), test("orphan")], {
    projects: { state, detail: "", items: [project("p-a", ["a", "t1"]), project("p-b", ["b"])], unassigned: [], unassigned_tests: ["orphan"] } });
}

beforeEach(() => window.localStorage.clear());

describe("scope (command-center-project-inbox)", () => {
  it("defaults to All projects, no disclosures and both panels open, and round-trips each preference by id", () => {
    expect(loadScope()).toBeNull();
    expect(loadTests()).toEqual([]);
    expect(loadPanels()).toEqual({ projects: false, sessions: false });
    saveScope(["p-a"]); saveTests(["p-a"]); savePanels({ projects: true, sessions: false });
    expect(JSON.parse(window.localStorage.getItem(SCOPE_KEY)!)).toEqual(["p-a"]);
    expect(loadScope()).toEqual(["p-a"]);
    expect(loadTests()).toEqual(["p-a"]);
    expect(loadPanels()).toEqual({ projects: true, sessions: false });
  });

  it("ignores corrupt or empty stored values", () => {
    for (const [key, value] of [[SCOPE_KEY, "[]"], [SCOPE_KEY, "{bad"], [TESTS_KEY, "[1]"], [PANELS_KEY, "{\"projects\":1}"]] as const) {
      window.localStorage.setItem(key, value);
    }
    expect(loadScope()).toBeNull();
    expect(loadTests()).toEqual([]);
    expect(loadPanels()).toEqual({ projects: false, sessions: false });
  });

  it("treats every saved project selected as All projects", () => {
    const items = world().projects.items;
    expect(normalizeScope(["p-a", "p-b"], items)).toBeNull();
    expect(normalizeScope(["p-a"], items)).toEqual(["p-a"]);
    expect(normalizeScope([], items)).toBeNull();
  });

  it("drops deleted project ids only from an OK store, keeping the same reference when nothing changed", () => {
    const kept = ["p-a"];
    expect(reconcileScope(kept, world())).toBe(kept);
    expect(reconcileScope(["p-gone", "p-a"], world())).toEqual(["p-a"]);
    expect(reconcileScope(["p-gone"], world())).toBeNull();
    expect(reconcileScope([NO_PROJECT], world())).toEqual([NO_PROJECT]);
    const transient = ["p-gone"];
    expect(reconcileScope(transient, world("unavailable"))).toBe(transient);
    expect(reconcileTests(["p-gone", "p-a", UNASSIGNED_TESTS], world())).toEqual(["p-a", UNASSIGNED_TESTS]);
    const tests = ["p-gone"];
    expect(reconcileTests(tests, world("unavailable"))).toBe(tests);
  });

  it("puts a session in scope by its server membership; No project only in the all-projects or No-project scope", () => {
    const fleet = world();
    const m = memberships(fleet);
    const card = (key: string) => fleet.sessions.find((c) => c.identity.key === key)!;
    const none = new Set<string>();
    expect(inScope(card("a"), m.get("a"), null, none)).toBe(true);
    expect(inScope(card("a"), m.get("a"), ["p-b"], none)).toBe(false);
    expect(inScope(card("loose"), m.get("loose"), null, none)).toBe(true);
    expect(inScope(card("loose"), m.get("loose"), ["p-a"], none)).toBe(false);
    expect(inScope(card("loose"), m.get("loose"), [NO_PROJECT], none)).toBe(true);
  });

  it("keeps a test session hidden until its own parent's disclosure is open", () => {
    const fleet = world();
    const m = memberships(fleet);
    const t1 = fleet.sessions.find((c) => c.identity.key === "t1")!;
    const orphan = fleet.sessions.find((c) => c.identity.key === "orphan")!;
    expect(inScope(t1, m.get("t1"), null, new Set())).toBe(false);
    expect(inScope(t1, m.get("t1"), null, new Set(["p-b"]))).toBe(false);
    expect(inScope(t1, m.get("t1"), null, new Set(["p-a"]))).toBe(true);
    expect(inScope(orphan, m.get("orphan"), null, new Set(["p-a"]))).toBe(false);
    expect(inScope(orphan, m.get("orphan"), null, new Set([UNASSIGNED_TESTS]))).toBe(true);
    expect(withDisclosedTests(fleet, m, new Set(["p-a"])).sessions.map((c) => c.identity.key)).toEqual(["a", "b", "loose", "t1"]);
  });

  it("counts regular sessions per project, tests separately, and both for No project", () => {
    const { byProject, none } = projectCounts(world());
    expect(byProject.get("p-a")).toEqual({ regular: 1, tests: 1 });
    expect(byProject.get("p-b")).toEqual({ regular: 1, tests: 0 });
    expect(none).toEqual({ regular: 1, tests: 1 });
  });
});
