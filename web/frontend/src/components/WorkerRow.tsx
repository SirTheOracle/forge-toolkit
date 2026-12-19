// cc-worker-live-activity: the Workers row (design-direction.md — the
// frontend-design skill was loaded for this direction). Flat, four seats, a 2 px "trace" under
// each name whose SHAPE carries the state; only a fresh working turn moves.
import { useEffect, useId, useRef, useState } from "react";
import type { CSSProperties } from "react";
import type { WorkersBlock } from "../types";
import { CLIENT_TICK_MS, isStale, receivedAt, seatView, tracePhase, workersSummary } from "../workers";
import Icon from "./Icon";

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
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}

/** The 2 px trace. Its phase is taken once, when it starts moving, from Date.now() % 1.8 s, so
 * every shuttle shares one clock and a re-render never restarts it (design-direction.md). */
function Trace({ trace, moving }: { trace: string; moving: boolean }) {
  const [phase] = useState(() => tracePhase(Date.now()));
  return <span className="worker-trace" data-trace={trace} data-moving={moving ? "true" : "false"}
    style={moving ? ({ "--trace-phase": phase } as CSSProperties) : undefined} aria-hidden="true" />;
}

export default function WorkerRow({ block, open = false, onOpenChange }: Props) {
  const id = useId();
  const now = useClientClock(block ? CLIENT_TICK_MS : 0);
  const prior = useRef<Record<string, string>>({});
  const [announcement, setAnnouncement] = useState("");
  const seats = block?.seats ?? [];
  const received = block ? receivedAt(block, now) : now;
  const views = block ? seats.map((seat) => ({ seat, view: seatView(seat, block, received, now) })) : [];
  // Announce newly waiting seats together. Keep the live region outside the collapsible body.
  const promptKey = views.map(({ view }) => `${view.label}=${view.trace === "prompt" ? view.word : ""}`).join("|");
  useEffect(() => {
    const next: Record<string, string> = {};
    const prompts: string[] = [];
    for (const { view } of views) {
      next[view.label] = view.trace === "prompt" ? view.word : "";
      if (view.trace === "prompt" && prior.current[view.label] === "") {
        prompts.push(`${view.label} is ${view.word.charAt(0).toLowerCase()}${view.word.slice(1)}`);
      }
    }
    prior.current = next;
    setAnnouncement(prompts.join(". "));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [promptKey]);
  if (!block || (seats.length === 0 && block.inventory_ok)) return null;

  const counts = workersSummary(block, received, now);
  const stale = isStale(block, received, now);
  const allIdle = !stale && block.inventory_ok && seats.every((seat) => seat.state === "idle");
  const summary = !block.inventory_ok
    ? [counts?.text, "Inventory unavailable"].filter(Boolean).join(" · ")
    : stale ? "No live reading" : counts?.text ?? (allIdle ? `${seats.length} idle` : "Workers");
  return (
    <>
      <button type="button" className="worker-toggle readout-toggle" aria-label={`Worker activity · ${summary}`}
        aria-expanded={open} aria-controls={id} onClick={() => onOpenChange?.(!open)}
        data-prompt={counts?.prompt ? "" : undefined}>
        <Icon name="terminal" />
        {summary}
        <Icon name="chevron-down" className="readout-chevron" />
      </button>
      <section className="worker-row readout-panel" id={id} aria-label="Workers" hidden={!open} tabIndex={open ? 0 : undefined}>
        {!block.inventory_ok && <p className="provenance">Worker inventory unavailable.</p>}
        {stale && <p className="provenance">No live worker readings.</p>}
        {seats.length > 0 && (
          <ul className="worker-list">
            {views.map(({ seat, view: v }) => (
              <li key={v.label} className="worker-seat" aria-label={v.phrase} data-tone={v.tone}>
                <span className="worker-name">{v.label}</span>
                <Trace key={`${v.trace}:${v.moving}`} trace={v.trace} moving={v.moving} />
                <span className="worker-state" title={v.meta ? `${v.word} · ${v.meta}` : v.word}>
                  <span className="worker-word">{v.word}</span>
                  {v.meta && <span className="worker-meta">{v.meta}</span>}
                </span>
                {seat.line && seat.line !== v.word && <span className="worker-evidence">{seat.line}</span>}
                {seat.observed_at && <span className="worker-evidence">Observed <time dateTime={seat.observed_at}>{seat.observed_at}</time></span>}
                {seat.since && !stale && <span className="worker-evidence">Since <time dateTime={seat.since}>{seat.since}</time></span>}
                {v.trace === "prompt" && <span className="worker-evidence">Respond in this worker’s tmux pane.</span>}
              </li>
            ))}
          </ul>
        )}
      </section>
      <p className="fi-sr-only" aria-live="polite">{announcement}</p>
    </>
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
