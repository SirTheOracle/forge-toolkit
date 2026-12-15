// cc-worker-live-activity: the Workers row (design-direction.md — the
// frontend-design skill was loaded for this direction). Flat, four seats, a 2 px "trace" under
// each name whose SHAPE carries the state; only a fresh working turn moves.
import { useEffect, useRef, useState } from "react";
import type { CSSProperties } from "react";
import type { WorkersBlock } from "../types";
import { CLIENT_TICK_MS, receivedAt, seatView, tracePhase } from "../workers";

/** Re-render every CLIENT_TICK_S so staleness and elapsed text advance with no new poll. */
export function useClientClock(intervalMs = CLIENT_TICK_MS): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!intervalMs) return undefined;           // 0 = no timer (an inbox row with no workers)
    const id = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(id);
  }, [intervalMs]);
  return now;
}

interface Props {
  block: WorkersBlock | null | undefined;
}

/** The 2 px trace. Its phase is taken once, when it starts moving, from Date.now() % 1.8 s, so
 * every shuttle shares one clock and a re-render never restarts it (design-direction.md). */
function Trace({ trace, moving }: { trace: string; moving: boolean }) {
  const [phase] = useState(() => tracePhase(Date.now()));
  return <span className="worker-trace" data-trace={trace} data-moving={moving ? "true" : "false"}
    style={moving ? ({ "--trace-phase": phase } as CSSProperties) : undefined} aria-hidden="true" />;
}

export default function WorkerRow({ block }: Props) {
  const now = useClientClock();
  const prior = useRef<Record<string, string>>({});
  const [announcement, setAnnouncement] = useState("");
  const seats = block?.seats ?? [];
  const received = block ? receivedAt(block, now) : now;
  const views = block ? seats.map((seat) => seatView(seat, block, received, now)) : [];
  // One polite announcement, only on ENTERING at_prompt (never on first sight, never working <-> idle).
  const promptKey = views.map((v) => `${v.label}=${v.trace === "prompt" ? v.word : ""}`).join("|");
  useEffect(() => {
    const next: Record<string, string> = {};
    let say = "";
    for (const v of views) {
      next[v.label] = v.trace === "prompt" ? v.word : "";
      const before = prior.current[v.label];
      if (v.trace === "prompt" && before !== undefined && before === "") say = `${v.label} is ${v.word.charAt(0).toLowerCase()}${v.word.slice(1)}`;
    }
    prior.current = next;
    if (say) setAnnouncement(say);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [promptKey]);
  if (!block || seats.length === 0) return null;
  return (
    <section className="worker-row" aria-label="Workers">
      <ul className="worker-list">
        {views.map((v) => (
          <li key={v.label} className="worker-seat" aria-label={v.phrase} data-tone={v.tone}>
            <span className="worker-name">{v.label}</span>
            <Trace key={`${v.trace}:${v.moving}`} trace={v.trace} moving={v.moving} />
            <span className="worker-state" title={v.meta ? `${v.word} · ${v.meta}` : v.word}>
              <span className="worker-word">{v.word}</span>
              {v.meta && <span className="worker-meta">{v.meta}</span>}
            </span>
          </li>
        ))}
      </ul>
      <p className="fi-sr-only" aria-live="polite">{announcement}</p>
    </section>
  );
}

/** The inbox's static summary (no motion, no trace). */
export function WorkersSummary({ summary }: { summary: { working: number; prompt: number } }) {
  return (
    <span className="fi-meta row-workers">
      {summary.working > 0 && <span>{summary.working} working</span>}
      {summary.working > 0 && summary.prompt > 0 && ", "}
      {summary.prompt > 0 && <span className="row-workers-prompt">{summary.prompt} at a prompt</span>}
    </span>
  );
}
