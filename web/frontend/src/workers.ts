// cc-worker-live-activity (design-direction.md): pure helpers for the Workers
// row and the inbox summary. Every word here says what is observed, never who must act.
import { elapsed } from "./activity";
import type { WorkerActivity, WorkersBlock } from "./types";

/** WORKERS_STALE_S: healthy maximum age 5.5 s (2 s slot + 2 s to the next publish + 1 s poll
 * + 0.5 s fetch) + one slot of margin. */
export const WORKERS_STALE_MS = 7500;
/** CLIENT_TICK_S: staleness and elapsed text are re-evaluated on this timer. */
export const CLIENT_TICK_MS = 500;

export type Trace = "turn" | "background" | "agents" | "prompt" | "idle" | "not_running" | "unconfirmed";
export type Tone = "work" | "prompt" | "quiet";

export interface SeatView {
  label: string;
  word: string;          // the state word, weight 600 in its signal colour
  meta: string;          // muted: elapsed, line
  trace: Trace;
  tone: Tone;
  moving: boolean;       // only a fresh working turn moves
  phrase: string;        // the list item's accessible name
}

// When the client first saw a block (by its server_now + observed_at): its receipt time. Shared by
// every component so the row and the inbox agree. A block that stops changing — a failed poll, a
// stuck worker loop, a backend that is gone — ages from its first receipt and turns stale.
const firstSeen = new Map<string, number>();
const blockKey = (block: WorkersBlock) => `${block.server_now}|${block.observed_at ?? ""}`;

export function receivedAt(block: WorkersBlock, now: number): number {
  const key = blockKey(block);
  const seen = firstSeen.get(key);
  if (seen !== undefined) return seen;
  if (firstSeen.size > 256) firstSeen.clear();
  firstSeen.set(key, now);
  return now;
}

/** Test seam: forget every receipt. */
export function resetReceipts(): void {
  firstSeen.clear();
}

/** Age of the reading in ms: server_now − observed_at + time since receipt. */
export function ageMs(block: WorkersBlock, received: number, now: number): number {
  const server = Date.parse(block.server_now);
  const observed = Date.parse(block.observed_at ?? "");
  if (!Number.isFinite(server) || !Number.isFinite(observed)) return Number.POSITIVE_INFINITY;
  return Math.max(0, server - observed) + Math.max(0, now - received);
}

export function isStale(block: WorkersBlock, received: number, now: number): boolean {
  return ageMs(block, received, now) > WORKERS_STALE_MS;
}

/** The server clock estimate the elapsed text is measured against. */
function serverNow(block: WorkersBlock, received: number, now: number): string {
  const server = Date.parse(block.server_now);
  return new Date((Number.isFinite(server) ? server : now) + Math.max(0, now - received)).toISOString();
}

const WORD: Record<string, string> = {
  permission: "At a permission prompt", question: "At a question", pane_gone: "Pane is gone",
  agent_exited: "Not running in its pane",
};

/** "4m" -> "4 minutes", "40s" -> "40 seconds", "1h 5m" -> "1 hour 5 minutes". */
export function spoken(short: string | null): string | null {
  if (!short) return null;
  const unit = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;
  return short.split(" ").map((part) => {
    const n = Number(part.slice(0, -1));
    const u = part.slice(-1);
    return u === "h" ? unit(n, "hour") : u === "m" ? unit(n, "minute") : unit(n, "second");
  }).join(" ");
}

/** "12 s old" for the stale meta. */
function oldText(ms: number): string {
  if (!Number.isFinite(ms)) return "";
  const s = Math.floor(ms / 1000);
  return s < 60 ? `${s} s old` : `${Math.floor(s / 60)} min old`;
}

/** Visible elapsed: "40 s", "4 min", "1 h 5 min" (tabular figures in CSS). */
function shown(short: string | null): string | null {
  return short ? short.replace(/(\d+)h/, "$1 h").replace(/(\d+)m/, "$1 min").replace(/(\d+)s/, "$1 s") : null;
}

/** "claude-opus: working, 4 minutes" — one phrase per seat. */
function said(label: string, word: string, ...rest: (string | null)[]): string {
  return [`${label}: ${word.toLowerCase().replace(" · ", ", ")}`, ...rest].filter(Boolean).join(", ");
}

export function seatView(seat: WorkerActivity, block: WorkersBlock, received: number, now: number): SeatView {
  if (isStale(block, received, now)) {
    return { label: seat.label, word: "No live reading", meta: oldText(ageMs(block, received, now)),
      trace: "unconfirmed", tone: "quiet", moving: false, phrase: said(seat.label, "No live reading") };
  }
  const short = seat.since ? elapsed(seat.since, serverNow(block, received, now)) : null;
  const meta = (...items: (string | null | undefined)[]) => items.filter(Boolean).join(" · ");
  switch (seat.state) {
    case "working": {
      const kind = seat.kind === "background" || seat.kind === "agents" ? seat.kind : "turn";
      const word = kind === "background" ? "Working · background" : kind === "agents" ? "Working · sub-agents" : "Working";
      return { label: seat.label, word, tone: "work", trace: kind, moving: kind === "turn",
        meta: meta(shown(short), kind === "background" ? "Background command" : null),
        phrase: said(seat.label, word, spoken(short)) };
    }
    case "at_prompt": {
      const word = WORD[seat.reason ?? "permission"] ?? "At a permission prompt";
      const extra = (seat.line ?? "").includes("background command running") ? "background command running" : null;
      return { label: seat.label, word, meta: meta(shown(short), extra), tone: "prompt", trace: "prompt",
        moving: false, phrase: said(seat.label, word, spoken(short), extra) };
    }
    case "idle": {
      const word = "Idle";
      return { label: seat.label, word, meta: shown(short) ?? "", tone: "quiet", trace: "idle", moving: false,
        phrase: said(seat.label, word, spoken(short)) };
    }
    case "not_running": {
      const word = WORD[seat.reason ?? "agent_exited"] ?? "Not running in its pane";
      return { label: seat.label, word, meta: "", tone: "quiet", trace: "not_running", moving: false,
        phrase: said(seat.label, word) };
    }
    default:
      return { label: seat.label, word: "No live reading", meta: "", tone: "quiet", trace: "unconfirmed",
        moving: false, phrase: said(seat.label, "No live reading") };
  }
}

/** The inbox's static phrase: "2 working, 1 at a prompt"; null when stale or nothing to say. */
export function workersSummary(block: WorkersBlock | null | undefined, received: number, now: number):
  { working: number; prompt: number; text: string } | null {
  if (!block || !(block.seats ?? []).length || isStale(block, received, now)) return null;
  const seats = block.seats ?? [];
  const working = seats.filter((s) => s.state === "working").length;
  const prompt = seats.filter((s) => s.state === "at_prompt").length;
  if (!working && !prompt) return null;
  const text = [working ? `${working} working` : null, prompt ? `${prompt} at a prompt` : null].filter(Boolean).join(", ");
  return { working, prompt, text };
}

/** Shared phase for every working shuttle (one clock, design-direction.md): a negative delay. */
export const TRACE_CYCLE_MS = 1800;
export function tracePhase(now: number): string {
  return `-${now % TRACE_CYCLE_MS}ms`;
}
