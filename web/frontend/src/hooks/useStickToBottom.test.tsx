import { describe, expect, it } from "vitest";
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
