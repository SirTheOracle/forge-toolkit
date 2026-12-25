import { useCallback, useLayoutEffect, useRef } from "react";
import type { RefObject } from "react";
import { shouldFollow } from "../session";

interface Anchor {
  row: HTMLElement;
  offset: number;
}

function readingAnchor(el: HTMLElement): Anchor | null {
  const viewport = el.getBoundingClientRect();
  const rows = el.querySelectorAll<HTMLElement>("[data-thread-anchor]");
  // Transcript rows are ordered vertically. Find the first row that meets the reading window.
  let first = 0;
  let end = rows.length;
  while (first < end) {
    const middle = Math.floor((first + end) / 2);
    if (rows[middle]!.getBoundingClientRect().bottom <= viewport.top) first = middle + 1;
    else end = middle;
  }
  const row = rows[first];
  const bounds = row?.getBoundingClientRect();
  return row && bounds && bounds.top < viewport.bottom ? { row, offset: bounds.top - viewport.top } : null;
}

function restoreAnchor(el: HTMLElement, anchor: Anchor | null): boolean {
  if (!anchor) return false;
  let row: HTMLElement | null = anchor.row;
  if (!el.contains(row)) {
    // Prepending earlier steps can change the first message ID (the group's React key).
    // Restore against the merged group if it still contains that former first step.
    const firstStep = row.dataset.workLogSteps?.split(" ", 1)[0];
    row = firstStep ? el.querySelector<HTMLElement>(`[data-work-log-steps~="${firstStep}"]`) : null;
  }
  if (!row) return false;
  const offset = row.getBoundingClientRect().top - el.getBoundingClientRect().top;
  el.scrollTop += offset - anchor.offset;
  return true;
}

function geometry(el: HTMLElement) {
  return { height: el.scrollHeight, width: el.clientWidth, viewportHeight: el.clientHeight };
}

function sameGeometry(before: ReturnType<typeof geometry> | null, next: ReturnType<typeof geometry>) {
  return before?.height === next.height && before.width === next.width && before.viewportHeight === next.viewportHeight;
}

/** Follow new turns within 80 px of the bottom. Retain the first visible row and its offset
 * through pagination, panel reflow and a trip into Details. The stacked mobile shell scrolls
 * the page and keeps its native browser anchoring. */
export function useStickToBottom(ref: RefObject<HTMLElement | null>, firstId: string | undefined,
  lastId: string | undefined, hidden = false) {
  const follow = useRef(true);
  const anchor = useRef<Anchor | null>(null);
  const lastTop = useRef(0);
  const measure = useRef<ReturnType<typeof geometry> | null>(null);
  const seen = useRef<{ first: string | undefined; last: string | undefined } | null>(null);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || hidden) return;
    const before = seen.current;
    if (getComputedStyle(el).overflowY !== "visible" && lastId !== undefined) {
      if (!before || before.last === undefined || (lastId !== before.last && follow.current)) {
        el.scrollTop = el.scrollHeight;
      } else if (firstId !== before.first && lastId === before.last) {
        if (!restoreAnchor(el, anchor.current) && measure.current) {
          el.scrollTop += el.scrollHeight - measure.current.height;
        }
      } else if (follow.current) {
        el.scrollTop = el.scrollHeight;
      } else {
        restoreAnchor(el, anchor.current);
      }
    }
    measure.current = geometry(el);
    lastTop.current = el.scrollTop;
    anchor.current = readingAnchor(el);
    seen.current = { first: firstId, last: lastId };
  }, [ref, firstId, lastId, hidden]);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || hidden) return;
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => {
      if (getComputedStyle(el).overflowY === "visible") return;
      const before = measure.current;
      const next = geometry(el);
      if (sameGeometry(before, next)) return;
      if (follow.current) el.scrollTop = el.scrollHeight;
      else restoreAnchor(el, anchor.current);
      measure.current = next;
      lastTop.current = el.scrollTop;
      anchor.current = readingAnchor(el);
    });
    const onScroll = () => {
      const next = geometry(el);
      const maxTop = Math.max(0, next.height - next.viewportHeight);
      const clampedTop = Math.min(lastTop.current, maxTop);
      // A disclosure may resize the viewport before an already queued scroll event fires.
      // Keep the established mode unless the position moved independently of that reflow.
      if (observer && !sameGeometry(measure.current, next) && Math.abs(el.scrollTop - clampedTop) < 1) return;
      lastTop.current = el.scrollTop;
      follow.current = shouldFollow(next.height, el.scrollTop, next.viewportHeight);
      anchor.current = readingAnchor(el);
    };
    el.addEventListener("scroll", onScroll, { passive: true });
    observer?.observe(el);
    if (el.firstElementChild) observer?.observe(el.firstElementChild);
    return () => {
      el.removeEventListener("scroll", onScroll);
      observer?.disconnect();
    };
  }, [ref, hidden]);

  // A disclosure is local reading activity. Accept its new geometry before the observer can
  // treat it as incoming content, leaving the reading position where the browser held it.
  return useCallback(() => {
    const el = ref.current;
    if (!el || hidden || getComputedStyle(el).overflowY === "visible") return;
    const next = geometry(el);
    measure.current = next;
    lastTop.current = el.scrollTop;
    anchor.current = readingAnchor(el);
    follow.current = shouldFollow(next.height, el.scrollTop, next.viewportHeight);
  }, [ref, hidden]);
}
