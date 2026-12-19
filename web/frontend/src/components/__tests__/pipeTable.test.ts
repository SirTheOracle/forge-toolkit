import { describe, expect, it } from "vitest";
import { pipeTable } from "../pipeTable";

describe("pipeTable", () => {
  it("F3: a bare prose continuation with a matching pipe count is not absorbed as a table row (T4)", () => {
    const lines = "| a | b |\n|---|---|\n| 1 | 2 |\nrun x | y now\nafter".split("\n");
    const block = pipeTable(lines, 0, () => false);
    expect(block?.table?.rows).toEqual([["1", "2"]]);
  });
});
