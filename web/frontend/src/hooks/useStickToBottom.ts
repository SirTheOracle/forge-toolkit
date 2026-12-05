import { useEffect, useLayoutEffect, useRef } from "react";
import type { RefObject } from "react";
import { shouldFollow } from "../session";

/**
 * Plan §3.4 item 4. The conversation opens at the newest message; a new message is followed only
 * when the owner is within 80px of the bottom; when earlier messages are prepended, the visible
 * message stays where it was (scrollTop is moved by the height added).
 *
 * While `hidden` (Details is open) the box is display:none and has no geometry, so nothing is
 * measured or scrolled. Revealing it re-runs the same rules against the last visible state, so a
 * message that arrived meanwhile is followed and the recorded height comes from real layout.
 */
export function useStickToBottom(ref: RefObject<HTMLElement | null>, firstId: string | undefined,
  lastId: string | undefined, hidden = false) {
  const follow = useRef(true);
  const seen = useRef<{ first: string | undefined; last: string | undefined; height: number } | null>(null);
  const hiddenNow = useRef(hidden);
  hiddenNow.current = hidden;
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const onScroll = () => {
      if (hiddenNow.current) return;                                      // no geometry while hidden
      follow.current = shouldFollow(el.scrollHeight, el.scrollTop, el.clientHeight);
    };
    el.addEventListener("scroll", onScroll);
    return () => el.removeEventListener("scroll", onScroll);
  }, [ref]);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || hidden) return;
    const before = seen.current;
    if (lastId !== undefined) {
      if (!before || before.last === undefined) {
        el.scrollTop = el.scrollHeight;                                   // open at the newest
      } else if (firstId !== before.first && lastId === before.last) {
        el.scrollTop += el.scrollHeight - before.height;                  // earlier page prepended
      } else if (lastId !== before.last && follow.current) {
        el.scrollTop = el.scrollHeight;                                   // follow a new message
      }
    }
    seen.current = { first: firstId, last: lastId, height: el.scrollHeight };
  }, [ref, firstId, lastId, hidden]);
}
