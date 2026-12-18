import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import SessionDetailsPanel from "../SessionDetailsPanel";
import { InitiativeStrip } from "../InitiativeProgress";
import { makeDetail, makeInitiative, stageFacts } from "../../test-fixtures";
import type { SessionDetailView } from "../../types";

const drafts = { get: () => "", set: vi.fn() } as never;

function panel(detail: SessionDetailView) {
  return render(<SessionDetailsPanel detail={detail} mutationsEnabled onAction={vi.fn()} busy={false} receipt={null}
    problem={null} drafts={drafts} onInsertResume={vi.fn()} />);
}

const fillShare = (root: ParentNode) => {
  const segs = Array.from(root.querySelectorAll(".initiative-seg"));
  return [segs.filter((s) => s.getAttribute("data-state") === "done").length, segs.length];
};

describe("Details: the Initiative row (cc-initiative-progress-bar S12b, R2)", () => {
  it("renders a mini bar with the strip's filled share, then title, n of N, skipped and the words", () => {
    const initiative = makeInitiative();
    const { container } = panel(makeDetail("a", { initiative, stage: stageFacts({ active_pipeline: "alpha" }) }));
    const row = container.querySelector(".initiative-detail")!;
    expect(row.previousElementSibling).toHaveTextContent(/^Initiative$/);
    const mini = row.querySelector(".initiative-mini")!;
    const strip = render(<InitiativeStrip initiative={initiative} />).container;
    expect(fillShare(mini)).toEqual(fillShare(strip));
    expect(fillShare(mini)).toEqual([initiative.done, initiative.total]);
    expect(row).toHaveTextContent("Quick fix · 1 of 3 steps · 4 skipped · Fix-qa");
    expect(row.nextElementSibling).toHaveTextContent(/^Active slug$/);
  });

  it("states the PR freshness contract when a PR is recorded", () => {
    const pr = { repo: "o/r", number: 7, url: "https://github.com/o/r/pull/7", state: "open" as const, recorded_at: "2026-12-12T09:00:00Z" };
    const { container } = panel(makeDetail("a", { initiative: makeInitiative({ shown_pr: pr, prs: [pr] }) }));
    expect(container.querySelector(".initiative-detail .provenance")).toHaveTextContent(
      "PR state is as recorded (2026-12-12T09:00:00Z): a PR merged on GitHub while the session is idle still reads open");
  });

  it("is absent — no bar, no count — when there is no readable initiative (C6)", () => {
    for (const initiative of [null, undefined, makeInitiative({ total: 0, done: 0 })]) {
      const { container, unmount } = panel(makeDetail("a", { initiative, stage: stageFacts({ active_pipeline: "alpha" }) }));
      expect(container.querySelector(".initiative-detail")).toBeNull();
      expect(container.querySelector(".initiative-mini")).toBeNull();
      expect(container.textContent).not.toMatch(/Initiative/);
      expect(container.textContent).not.toMatch(/\d+ of \d+/);
      unmount();
    }
  });
});

it("moves keyboard focus to each Details section without opening or closing the thread", () => {
  panel(makeDetail("a"));
  for (const name of ["Session", "Stage facts", "Actions", "Feed", "Sources"]) {
    const button = screen.getByRole("button", { name });
    const destination = screen.getByRole("region", { name });
    expect(button).toHaveAttribute("aria-controls", destination.id);
    fireEvent.click(button);
    expect(destination).toHaveFocus();
  }
});
