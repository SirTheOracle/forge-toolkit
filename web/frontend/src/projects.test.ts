import { describe, expect, it } from "vitest";
import { basename, LOCATION_WORD, projectBlocks, projectNames } from "./projects";
import { makeCard, makeFleet } from "./test-fixtures";
import type { ProjectView } from "./types";

const project = (id: string, name: string, members: ProjectView["members"] = []): ProjectView =>
  ({ id, name, directory: `/r/${name}`, origin: "seed", members, launchable: true, launch_blocker: "" });

describe("projects helpers", () => {
  it("maps member session handles to their project name", () => {
    const fleet = makeFleet([makeCard("a"), makeCard("b"), makeCard("c")], {
      projects: { state: "ok", detail: "", unassigned: [],
        items: [project("p-1", "one", [{ session_key: "a", location: "root" }, { session_key: "b", location: "worktree" }]),
                project("p-2", "two")] },
    });
    expect(projectNames(fleet)).toEqual({ a: "one", b: "one" });
    expect(projectNames(null)).toEqual({});
  });

  it("groups member cards per project in fleet order and keeps zero-session projects", () => {
    const fleet = makeFleet([makeCard("a"), makeCard("b")], {
      projects: { state: "ok", detail: "", items: [
        project("p-1", "one", [{ session_key: "b", location: "worktree" }, { session_key: "a", location: "root" }]),
        project("p-2", "empty")],
        unassigned: [] },
    });
    const { blocks } = projectBlocks(fleet);
    expect(blocks.map((b) => [b.project.name, b.members.map((m) => m.card.identity.key)])).toEqual([["one", ["b", "a"]], ["empty", []]]);
  });

  it("drops members and unassigned entries whose card is not in the fleet", () => {
    const fleet = makeFleet([makeCard("a")], {
      projects: { state: "ok", detail: "", items: [project("p-1", "one", [{ session_key: "gone", location: "root" }])],
        unassigned: [{ session_key: "a", in_git: false, suggested_name: null, suggested_directory: null },
                     { session_key: "gone", in_git: true, suggested_name: "x", suggested_directory: "/x" }] },
    });
    const { blocks, unassigned } = projectBlocks(fleet);
    expect(blocks[0]!.members).toEqual([]);
    expect(unassigned.map((u) => u.card.identity.key)).toEqual(["a"]);
  });

  it("names locations and basenames", () => {
    expect(LOCATION_WORD).toEqual({ root: "project root", worktree: "worktree", other: "subfolder" });
    expect(basename("/a/b/c/")).toBe("c");
    expect(basename("/")).toBe("/");
  });
});
