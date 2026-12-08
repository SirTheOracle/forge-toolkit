import { beforeEach, describe, expect, it } from "vitest";
import { buildInbox, needCount } from "./inbox";
import { makeCard, makeFleet } from "./test-fixtures";
import { loadShowTest, saveShowTest, SHOW_TEST_KEY, testCount, visibleFleet } from "./visibility";
import type { SessionCard } from "./types";

const testCard = (key: string, over: Partial<SessionCard> = {}) => {
  const card = makeCard(key, over);
  return { ...card, identity: { ...card.identity, ephemeral: true } };
};

describe("visibleFleet: the one place test sessions are hidden", () => {
  beforeEach(() => window.localStorage.clear());

  it("hides test sessions by default and keeps them when shown", () => {
    const fleet = makeFleet([makeCard("real"), testCard("fbid1"), testCard("fbid2")]);
    expect(testCount(fleet)).toBe(2);
    expect(visibleFleet(fleet, false).sessions.map((c) => c.identity.key)).toEqual(["real"]);
    expect(visibleFleet(fleet, true)).toBe(fleet);
  });

  it("returns the same fleet when nothing is a test session", () => {
    const fleet = makeFleet([makeCard("real")]);
    expect(testCount(fleet)).toBe(0);
    expect(visibleFleet(fleet, false)).toBe(fleet);
    expect(visibleFleet(undefined, false)).toBeUndefined();
  });

  it("drops hidden sessions from project members and unassigned entries", () => {
    const fleet = makeFleet([makeCard("real"), testCard("fbid1")]);
    fleet.projects = { state: "ok", detail: "", unassigned: [
        { session_key: "fbid1", in_git: false, suggested_name: null, suggested_directory: null }],
      items: [{ id: "p-aaaaaaaaaaaa", name: "x", directory: "/p", origin: "seed", launchable: true, launch_blocker: "",
        members: [{ session_key: "real", location: "root" }, { session_key: "fbid1", location: "other" }] }] };
    const out = visibleFleet(fleet, false);
    expect(out.projects.items[0]!.members.map((m) => m.session_key)).toEqual(["real"]);
    expect(out.projects.unassigned).toEqual([]);
  });

  it("keeps hidden sessions' items out of the inbox and the need count", () => {
    const fleet = makeFleet([makeCard("real"), testCard("fbid1", { open_ask_count: 2, status: "waiting_owner" })]);
    expect(needCount(buildInbox(fleet, {}, {}))).toBe(1);
    const rows = buildInbox(visibleFleet(fleet, false), {}, {});
    expect(rows.map((r) => r.key)).toEqual(["real"]);
    expect(needCount(rows)).toBe(0);
  });

  it("persists the choice under one localStorage key", () => {
    expect(loadShowTest()).toBe(false);
    saveShowTest(true);
    expect(window.localStorage.getItem(SHOW_TEST_KEY)).toBe("1");
    expect(loadShowTest()).toBe(true);
    saveShowTest(false);
    expect(loadShowTest()).toBe(false);
  });
});
