import { describe, expect, it, vi } from "vitest";
import { renderHook } from "@testing-library/react";
import { useStickToBottom } from "./useStickToBottom";

/** jsdom has no layout: give one box settable geometry so the hook's arithmetic can be checked. */
function box(height: number, client = 200) {
  const el = document.createElement("div");
  const geo = { height, client, top: 0 };
  Object.defineProperty(el, "scrollHeight", { get: () => geo.height });
  Object.defineProperty(el, "clientHeight", { get: () => geo.client });
  Object.defineProperty(el, "scrollTop", { get: () => geo.top, set: (v: number) => { geo.top = v; } });
  return { el, geo, ref: { current: el } };
}
type Props = { first?: string; last?: string; hidden?: boolean };
function mount(ref: { current: HTMLElement }, initial: Props) {
  return renderHook(({ first, last, hidden }: Props) => useStickToBottom(ref, first, last, hidden), { initialProps: initial });
}

describe("useStickToBottom (plan §3.4 item 4)", () => {
  it("opens at the newest message", () => {
    const { geo, ref } = box(1000);
    mount(ref, { first: "m1", last: "m9" });
    expect(geo.top).toBe(1000);
  });

  it("keeps the visible message in place when an earlier page is prepended", () => {
    const { geo, ref } = box(1000);
    const view = mount(ref, { first: "m5", last: "m9" });
    geo.top = 300;                                   // the owner scrolled up to read
    geo.height = 1500;                               // 500px of earlier messages arrive above
    view.rerender({ first: "m1", last: "m9" });
    expect(geo.top).toBe(800);
  });

  it("anchors on the same work log when earlier steps change its React key", () => {
    const { el, geo, ref } = box(1000);
    el.getBoundingClientRect = () => DOMRect.fromRect({ y: 0, height: geo.client });
    const original = document.createElement("li");
    original.dataset.threadAnchor = "";
    original.dataset.workLogSteps = "m5 m6";
    original.getBoundingClientRect = () => DOMRect.fromRect({ y: 140 - geo.top, height: 280 });
    el.append(original);
    const view = mount(ref, { first: "m5", last: "m9" });
    geo.top = 170;
    el.dispatchEvent(new Event("scroll"));

    const merged = document.createElement("li");
    merged.dataset.threadAnchor = "";
    merged.dataset.workLogSteps = "m1 m5 m6";
    merged.getBoundingClientRect = () => DOMRect.fromRect({ y: 180 - geo.top, height: 280 });
    original.replaceWith(merged);
    geo.height = 1200;
    view.rerender({ first: "m1", last: "m9" });
    expect(geo.top).toBe(210);
    expect(merged.getBoundingClientRect().top).toBe(-30);
  });

  it("keeps the reading position on an explicit disclosure and uses the new 80 px distance", () => {
    let resize = () => {};
    vi.stubGlobal("ResizeObserver", class {
      constructor(callback: () => void) { resize = callback; }
      observe() {}
      disconnect() {}
    });
    try {
      const { el, geo, ref } = box(1000);
      const view = mount(ref, { first: "m1", last: "m9" });
      geo.top = 800;
      el.dispatchEvent(new Event("scroll"));
      geo.height = 1200;
      view.result.current();
      resize();
      expect(geo.top).toBe(800);
      geo.height = 1300;
      view.rerender({ first: "m1", last: "m10" });
      expect(geo.top).toBe(800);
      view.unmount();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("does not follow a new message when the owner has scrolled more than 80px up", () => {
    const { el, geo, ref } = box(1000);
    const view = mount(ref, { first: "m1", last: "m9" });
    geo.top = 100;
    el.dispatchEvent(new Event("scroll"));           // 1000 - 100 - 200 = 700px from the bottom
    geo.height = 1200;
    view.rerender({ first: "m1", last: "m10" });
    expect(geo.top).toBe(100);
  });

  it("follows a new message when the owner is within 80px of the bottom", () => {
    const { el, geo, ref } = box(1000);
    const view = mount(ref, { first: "m1", last: "m9" });
    geo.top = 750;
    el.dispatchEvent(new Event("scroll"));           // 50px from the bottom
    geo.height = 1200;
    view.rerender({ first: "m1", last: "m10" });
    expect(geo.top).toBe(1200);
  });

  it("keeps following when a queued scroll event arrives between a resize and its observer", () => {
    let resize = () => {};
    vi.stubGlobal("ResizeObserver", class {
      constructor(callback: () => void) { resize = callback; }
      observe() {}
      disconnect() {}
    });
    try {
      const { el, geo, ref } = box(1000, 300);
      const view = mount(ref, { first: "m1", last: "m9" });
      geo.top = 700;
      el.dispatchEvent(new Event("scroll"));
      geo.client = 140;
      el.dispatchEvent(new Event("scroll"));
      resize();
      expect(geo.top).toBe(1000);
      view.unmount();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("restores the visible row offset after height changes above it during reflow", () => {
    let resize = () => {};
    class LayoutObserver {
      constructor(callback: () => void) { resize = callback; }
      observe() {}
      disconnect() {}
    }
    vi.stubGlobal("ResizeObserver", LayoutObserver);
    try {
      const { el, geo, ref } = box(1000);
      const original = document.createElement("ol");
      const row = document.createElement("li");
      row.dataset.threadAnchor = "";
      let rowTop = 140;
      el.append(original);
      original.append(row);
      el.getBoundingClientRect = () => DOMRect.fromRect({ y: 0, height: geo.client });
      row.getBoundingClientRect = () => DOMRect.fromRect({ y: rowTop - geo.top, height: 280 });

      const view = mount(ref, { first: "m1", last: "m9" });
      geo.top = 170;
      el.dispatchEvent(new Event("scroll"));
      rowTop += 95;
      geo.height += 95;
      resize();
      expect(geo.top).toBe(265);
      expect(row.getBoundingClientRect().top).toBe(-30);

      view.rerender({ first: "m1", last: "m9", hidden: true });
      geo.top = 0;
      view.rerender({ first: "m1", last: "m9", hidden: false });
      expect(geo.top).toBe(265);
      view.unmount();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("measures nothing while hidden, follows on reveal, and keeps prepend arithmetic on real heights", () => {
    const { el, geo, ref } = box(1000);
    const view = mount(ref, { first: "m5", last: "m9" });
    expect(geo.top).toBe(1000);
    // Details opens: the box is display:none, so it reports no geometry.
    geo.height = 0; geo.client = 0; geo.top = 0;
    view.rerender({ first: "m5", last: "m9", hidden: true });
    el.dispatchEvent(new Event("scroll"));
    view.rerender({ first: "m5", last: "m10", hidden: true });   // a reply arrives while hidden
    // Details closes: the browser restores the old offset and the new message is below it.
    geo.height = 1200; geo.client = 200; geo.top = 1000;
    view.rerender({ first: "m5", last: "m10", hidden: false });
    expect(geo.top).toBe(1200);
    // The next earlier page uses the height recorded on reveal, not the hidden 0.
    geo.top = 400; geo.height = 1700;
    view.rerender({ first: "m1", last: "m10", hidden: false });
    expect(geo.top).toBe(900);
  });
});
