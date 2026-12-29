/// <reference types="node" />
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { InitiativeMini, InitiativeStrip, skippedTitle } from "../InitiativeProgress";
import { initiativeStep, makeInitiative } from "../../test-fixtures";
import type { InitiativePR, InitiativeProgress } from "../../types";
import type { RichLinks } from "../../links";

// Vitest runs with css: false, so jsdom does no layout. Geometry is asserted STRUCTURALLY here — the
// segments are exactly the counted steps, all the same class (flex: 1 1 0, no inline width), and the
// filled ones are exactly the done ones — and MEASURED in pixels in e2e/initiative.spec.ts.

const segs = (root: ParentNode) => Array.from(root.querySelectorAll(".initiative-seg"));
const filled = (root: ParentNode) => segs(root).filter((s) => s.getAttribute("data-state") === "done");

function share(root: ParentNode): [number, number] {
  for (const seg of segs(root)) expect((seg as HTMLElement).style.width).toBe("");   // equal width by class only
  return [filled(root).length, segs(root).length];
}

const pr = (state: InitiativePR["state"], over: Partial<InitiativePR> = {}): InitiativePR => ({
  repo: "o/r", number: 7, url: "https://github.com/o/r/pull/7", state, recorded_at: "2026-12-12T09:00:00Z", ...over });

function strip(initiative: InitiativeProgress | null, status?: string, links?: RichLinks) {
  return render(<InitiativeStrip initiative={initiative} status={status} links={links} />);
}

describe("InitiativeStrip / InitiativeMini: nothing without data (C6)", () => {
  it("renders nothing for a null initiative or a zero total", () => {
    for (const value of [null, undefined, makeInitiative({ total: 0, done: 0 })]) {
      const a = render(<InitiativeStrip initiative={value} />);
      const b = render(<InitiativeMini initiative={value} />);
      expect(a.container).toBeEmptyDOMElement();
      expect(b.container).toBeEmptyDOMElement();
      a.unmount(); b.unmount();
    }
  });
});

describe("track geometry (R2): counted segments only, whole done fill = done/total = text = ARIA", () => {
  it("gives skipped steps no segment and names them in the words and the tooltip", () => {
    const { container } = strip(makeInitiative());
    expect(segs(container)).toHaveLength(3);
    expect(container.querySelector(".initiative-meta")).toHaveTextContent("1 of 3 steps · 4 skipped · Fix-qa");
    const tip = container.querySelector(".initiative-strip")!.getAttribute("title")!;
    expect(tip).toContain("Skipped: Reproduce — started at fix-code; Investigate — started at fix-code");
    expect(tip).toBe(skippedTitle(makeInitiative()));
  });

  it("fills 1/3, 2/3 and 3/3 of a quick fix on the strip and the mini bar alike, equal to ARIA and the text", () => {
    const steps = makeInitiative().steps;
    const stages: InitiativeProgress[] = [
      makeInitiative(),
      makeInitiative({ done: 2, current_step: "pr", condition: "ready_for_pr", text: "Ready for PR",
        steps: [...steps.slice(0, 5), initiativeStep("fix-qa", "done"), initiativeStep("pr", "current", { title: "Pull request" })] }),
      makeInitiative({ done: 3, current_step: "pr", condition: "pr_merged", text: "PR #7 merged", shown_pr: pr("merged"),
        prs: [pr("merged")],
        steps: [...steps.slice(0, 5), initiativeStep("fix-qa", "done"), initiativeStep("pr", "done", { title: "Pull request" })] }),
    ];
    for (const value of stages) {
      const s = strip(value);
      const m = render(<InitiativeMini initiative={value} />);
      const bar = s.getByRole("progressbar");
      expect(share(s.container)).toEqual([value.done, value.total]);
      expect(share(m.container)).toEqual([value.done, value.total]);
      expect(bar).toHaveAttribute("aria-valuenow", String(value.done));
      expect(bar).toHaveAttribute("aria-valuemax", String(value.total));
      expect(s.container.querySelector(".initiative-count")).toHaveTextContent(`${value.done} of ${value.total} steps`);
      expect(m.container).toHaveTextContent(`${value.done} of ${value.total}`);
      s.unmount(); m.unmount();
    }
  });

  it("an open PR adds no filled width: the PR segment is current (outlined), never part-filled", () => {
    const value = makeInitiative({ done: 2, current_step: "pr", condition: "pr_open", text: "PR #7 open · recorded 2026-12-12",
      shown_pr: pr("open"), prs: [pr("open")],
      steps: [...makeInitiative().steps.slice(0, 5), initiativeStep("fix-qa", "done"), initiativeStep("pr", "current", { title: "Pull request" })] });
    const { container } = strip(value);
    expect(share(container)).toEqual([2, 3]);
    const last = segs(container)[2]!;
    expect(last).toHaveAttribute("data-state", "current");
    expect(last).toHaveAttribute("data-current", "");
    expect(last.children).toHaveLength(0);
  });

  it("ticked tasks add no filled width: 2 solid ticks of 3 in the outline colour, and words", () => {
    const value = makeInitiative({ steps: [initiativeStep("fix", "done"),
      initiativeStep("fix-qa", "current", { units_done: 2, units_total: 3, task_noun: "commit group" }),
      initiativeStep("pr", "todo")], skipped: 0, text: "Fix-qa · 2 of 3 commit groups done" });
    const { container, getByRole } = strip(value);
    expect(share(container)).toEqual([1, 3]);
    const ticks = Array.from(container.querySelectorAll(".initiative-tick"));
    expect(ticks).toHaveLength(3);
    expect(ticks.filter((t) => t.hasAttribute("data-done"))).toHaveLength(2);
    for (const tick of ticks) expect(tick).not.toHaveClass("initiative-seg");      // excluded from fill by class
    expect(container).toHaveTextContent("2 of 3 commit groups done");
    expect(getByRole("progressbar").getAttribute("aria-valuetext")).toContain("2 of 3 commit groups done");
    expect(render(<InitiativeMini initiative={value} />).container.querySelector(".initiative-tick")).toBeNull();
  });

  it("draws the progress mark only on the current non-done step: ticks up to 6, an underline above", () => {
    const many = makeInitiative({ steps: [initiativeStep("fix", "done", { units_done: 2, units_total: 3 }),
      initiativeStep("fix-qa", "current", { units_done: 2, units_total: 8 }), initiativeStep("pr", "todo")], skipped: 0 });
    const { container } = strip(many);
    const [done, current] = segs(container);
    expect(done!.querySelector(".initiative-tick")).toBeNull();
    const line = current!.querySelector(".initiative-tick-line") as HTMLElement;
    expect(line).not.toBeNull();
    expect(line.style.width).toBe("25%");
    expect(done).toHaveAttribute("title", "Fix done · 2 of 3 tasks recorded");
  });

  it("marks unrecorded steps with their own state and title", () => {
    const value = makeInitiative({ steps: [initiativeStep("proposal", "unrecorded"), initiativeStep("qa", "current"),
      initiativeStep("pr", "todo")], skipped: 0, done: 0, current_step: "qa" });
    const { container } = strip(value);
    expect(segs(container).map((s) => s.getAttribute("data-state"))).toEqual(["unrecorded", "current", "todo"]);
    expect(segs(container)[0]).toHaveAttribute("title", "Proposal — no completion recorded");
    expect(share(container)).toEqual([0, 3]);
  });
});

describe("tone and words", () => {
  it("uses the warning tone while waiting on the owner, danger on attention, else the accent", () => {
    const cases: [string | undefined, boolean, string][] = [
      ["waiting_owner", false, "warn"], ["waiting_terminal", true, "warn"], ["working", true, "danger"], ["working", false, "accent"]];
    for (const [status, attention, toneName] of cases) {
      const { container, unmount } = strip(makeInitiative({ attention }), status);
      expect(container.querySelector("[data-current]")).toHaveAttribute("data-tone", toneName);
      unmount();
    }
  });

  it("agrees across the accessible name, aria-valuetext and the visible text", () => {
    const value = makeInitiative({ text: "Fix-qa · issues remain", condition: "issues", attention: true });
    const { getByRole } = strip(value);
    expect(getByRole("region", { name: "Initiative: Quick fix" })).toBeInTheDocument();
    const bar = getByRole("progressbar", { name: "Quick fix progress" });
    expect(bar).toHaveAttribute("aria-valuetext", "1 of 3 steps done. Fix-qa · issues remain");
    expect(screen.getByText(/Fix-qa · issues remain/, { selector: ".initiative-text" })).toBeVisible();
  });

  it("shows the merged, closed and ready headlines the backend computed", () => {
    for (const text of ["PR #7 merged", "Closed: superseded · PR #7 closed", "Ready for PR"]) {
      const { container, unmount } = strip(makeInitiative({ text }));
      expect(container.querySelector(".initiative-text")).toHaveTextContent(text);
      unmount();
    }
  });

  it("shows the open's refusal or failure note on the PR chip, as RichText's links do", async () => {
    const links: RichLinks = { known: () => undefined, resolve: vi.fn(async () => undefined),
      open: vi.fn(async () => "It could not be opened.") };
    strip(makeInitiative({ shown_pr: pr("open") }), undefined, links);
    fireEvent.click(screen.getByRole("button", { name: "Open https://github.com/o/r/pull/7 in browser" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("It could not be opened.");
  });

  it("links the PR chip only through the orchestrator-link rule; otherwise plain text", () => {
    const links: RichLinks = { known: () => undefined, resolve: vi.fn(async () => undefined), open: vi.fn(async () => null) };
    const linked = strip(makeInitiative({ shown_pr: pr("open") }), undefined, links);
    expect(linked.container.querySelector(".initiative-pr .rich-link")).toHaveTextContent("PR #7 open");
    fireEvent.click(screen.getByRole("button", { name: "Open https://github.com/o/r/pull/7 in browser" }));
    expect(links.open).toHaveBeenCalledWith({ kind: "url", text: "https://github.com/o/r/pull/7" }, expect.any(Function));  // the backend open
    linked.unmount();
    const bare = strip(makeInitiative({ shown_pr: pr("open") }));
    expect(bare.container.querySelector(".initiative-pr .rich-link")).toBeNull();
    expect(bare.container.querySelector(".initiative-pr")).toHaveTextContent("PR #7 open");
    bare.unmount();
    const noUrl = strip(makeInitiative({ shown_pr: pr("merged", { url: null }) }), undefined, links);
    expect(noUrl.container.querySelector(".initiative-pr .rich-link")).toBeNull();
    expect(noUrl.container.querySelector(".initiative-pr")).toHaveTextContent("PR #7 merged");
  });

  it("expands skipped, unrecorded and current steps, and opens every recorded PR by repository", async () => {
    const open = pr("open", { repo: "a/x", number: 5, url: "https://github.com/a/x/pull/5" });
    const merged = pr("merged", { repo: "b/y", number: 5, url: "https://github.com/b/y/pull/5" });
    const steps = [initiativeStep("prep", "skipped", { skip_reason: "already done" }),
      initiativeStep("qa", "unrecorded"), initiativeStep("verify", "current", { units_done: 1, units_total: 3 })];
    const initiative = makeInitiative({ done: 0, total: 2, skipped: 1, steps, current_step: "verify",
      shown_pr: open, prs: [open, merged] });
    const onOpenChange = vi.fn();
    const links: RichLinks = { known: () => undefined, resolve: vi.fn(async () => undefined),
      open: vi.fn(async () => "Open refused.") };
    const ui = render(<InitiativeStrip initiative={initiative} links={links} onOpenChange={onOpenChange} />);
    const toggle = screen.getByRole("button", { name: "Pipeline steps" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("list", { name: "Recorded pull requests" })).toBeNull();
    fireEvent.click(toggle);
    expect(onOpenChange).toHaveBeenCalledWith(true);
    ui.rerender(<InitiativeStrip initiative={initiative} links={links} open onOpenChange={onOpenChange} />);
    const panel = document.getElementById(toggle.getAttribute("aria-controls")!);
    expect(panel).toHaveTextContent("already done");
    expect(panel).toHaveTextContent("no completion recorded");
    expect(panel?.querySelector('[aria-current="step"]')).toHaveTextContent("1 of 3 tasks done");
    const prs = within(screen.getByRole("list", { name: "Recorded pull requests" }));
    expect(prs.getAllByRole("listitem")).toHaveLength(2);
    fireEvent.click(prs.getByRole("button", { name: "Open https://github.com/b/y/pull/5 in browser" }));
    expect(links.open).toHaveBeenCalledWith({ kind: "url", text: merged.url }, expect.any(Function));
    expect(await prs.findByRole("alert")).toHaveTextContent("Open refused.");
  });

  it("names only the shown PR, repo-qualified across repositories, and lists every PR in the tooltip (R3, U3)", () => {
    const open = pr("open", { repo: "a/x", number: 5, url: "https://github.com/a/x/pull/5" });
    const merged = pr("merged", { repo: "b/y", number: 5, url: "https://github.com/b/y/pull/5" });
    const two = strip(makeInitiative({ shown_pr: open, prs: [merged, open], condition: "pr_open",
      text: "PR a/x#5 open · recorded 2026-12-12 · +1 other PR" }));
    const chip = two.container.querySelector(".initiative-pr")!;
    expect(chip).toHaveTextContent("PR a/x#5 open");
    expect(chip).toHaveAttribute("data-state", "open");
    expect(chip).toHaveAttribute("title", "b/y#5 merged\na/x#5 open");
    two.unmount();
    const one = strip(makeInitiative({ shown_pr: pr("open"), prs: [pr("open")] }));
    expect(one.container.querySelector(".initiative-pr")).toHaveTextContent("PR #7 open");
    expect(one.container.querySelector(".initiative-pr")).not.toHaveAttribute("title");
  });
});

describe("cc-progress-bar-settles: a settled run renders the backend's settlement (F1, F2)", () => {
  const merged = pr("merged", { number: 148, url: "https://github.com/o/r/pull/148" });
  const settled = (over: Partial<InitiativeProgress>) => makeInitiative({ condition: "closed", closed: true,
    closed_reason: "merged", shown_pr: merged, prs: [merged], ...over });

  it("F1: a merged quick fix with a derived skip is full, has no in-progress segment and names the reason", () => {
    const steps = [...makeInitiative().steps.slice(0, 5),
      initiativeStep("fix-qa", "skipped", { title: "Fix QA", skip_reason: "not run in this initiative before the PR merged" }),
      initiativeStep("pr", "done", { title: "Pull request" })];
    for (const current_step of [null, "pr"]) {
      const value = settled({ done: 2, total: 2, skipped: 5, current_step, text: "PR #148 merged", steps });
      const s = strip(value);
      const m = render(<InitiativeMini initiative={value} />);
      for (const root of [s.container, m.container]) {
        expect(root.querySelector("[data-current]")).toBeNull();
        expect(share(root)).toEqual([2, 2]);                                    // a full track
      }
      expect(s.container.querySelector(".initiative-meta")).toHaveTextContent("2 of 2 steps · 5 skipped · PR #148 merged");
      expect(s.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "2");
      expect(s.container.querySelector(".initiative-strip")!.getAttribute("title"))
        .toContain("Fix QA — not run in this initiative before the PR merged");
      expect(m.container).toHaveTextContent("2 of 2");
      s.unmount(); m.unmount();
    }
  });

  it("F2: a named gap on a merged run stays unfilled with its tooltip, and the mini bar shows the same count", () => {
    const steps = [...["proposal", "review", "incorporate", "implementation", "impl-review", "coding", "qa"]
      .map((id) => initiativeStep(id, "done")), initiativeStep("verify", "unrecorded", { title: "Verify" }),
      initiativeStep("pr", "done", { title: "Pull request" })];
    const value = makeInitiative({ kind: "build", steps, done: 8, total: 9, skipped: 0, current_step: "pr",
      condition: "pr_merged", text: "PR #1058 merged · no completion recorded: Verify" });
    const s = strip(value);
    const m = render(<InitiativeMini initiative={value} />);
    const gap = segs(s.container).find((seg) => seg.getAttribute("data-state") === "unrecorded")!;
    expect(gap).toHaveAttribute("title", "Verify — no completion recorded");
    expect(gap).not.toHaveAttribute("data-current");
    expect(s.container.querySelector("[data-current]")).toBeNull();
    expect(m.container.querySelector("[data-current]")).toBeNull();
    expect(share(s.container)).toEqual([8, 9]);
    expect(share(m.container)).toEqual([8, 9]);
    expect(m.container).toHaveTextContent("8 of 9");
    expect(s.container.querySelector(".initiative-meta"))
      .toHaveTextContent("8 of 9 steps · PR #1058 merged · no completion recorded: Verify");
  });
});

describe("S12b: every initiative-naming surface is enumerated", () => {
  it("finds active_pipeline only in the four listed render sites (plus the type and the test factory)", () => {
    const src = resolve(process.cwd(), "src");
    const files: string[] = [];
    const walk = (dir: string) => {
      for (const name of readdirSync(dir)) {
        const path = join(dir, name);
        if (statSync(path).isDirectory()) { if (name !== "__tests__") walk(path); continue; }
        if (/\.(ts|tsx)$/.test(name) && !/\.test\.(ts|tsx)$/.test(name)) files.push(path);
      }
    };
    walk(src);
    const sites = files.filter((f) => readFileSync(f, "utf8").includes("active_pipeline")).map((f) => relative(src, f)).sort();
    const RENDER = ["components/Inbox.tsx", "components/SessionDetail.tsx", "components/SessionDetailsPanel.tsx", "inbox.ts"];
    expect(sites).toEqual([...RENDER, "test-fixtures.ts", "types.ts"].sort());
    // Every render site also carries the initiative (the bar or its count), so a new surface that
    // names the slug cannot silently miss it.
    for (const site of RENDER) expect(readFileSync(join(src, site), "utf8"), site).toMatch(/initiative/);
  });
});
