// The selected session's Orchestrator activity banner (command-center-activity-banner), as pure
// data. The former StageLine rules (F-009, F-029, F-034, F-036) are kept here unchanged in their
// precedence; they now fill separate fields: the state, the current activity, its evidence and
// freshness qualifiers, the last completed stage and what the owner must do. Imports types plus
// the session and text helpers only.
import type { AwaitingOwner, OrchestratorSummary, SessionDetailView } from "./types";
import { askFor, itemLine, ownerItems } from "./session";
import { relativeAge } from "./text";

export type ActivityState = OrchestratorSummary["state"];
/** calm blue for work, violet for a queue, amber for an owner action, neutral otherwise. */
export type ActivityTone = "queued" | "working" | "attention" | "neutral";

export const STATE_LABEL: Record<ActivityState, string> = {
  queued: "Queued",
  working: "Working",
  waiting_work: "Waiting on background work",
  waiting_owner: "Waiting for you",
  waiting_terminal: "Waiting for you in the terminal",
  idle: "Idle",
  unknown: "Status unconfirmed",
};

/** The orchestrator's turn is open and no tool, agent or worker wait is running: it is reading,
 * planning or writing. Shown in place of "Working" so thinking never looks like work (the state
 * itself, and what assistive technology hears, stay "Working"). */
export const THINKING_LABEL = "Thinking";
export const THINKING_LINE = "Planning the next step or writing a reply";

export const UNAVAILABLE = "Orchestrator status unavailable for this session.";
export const STALE_NOTE = "collection deferred; showing the last good view";
export const NO_COMPLETION = "No completed stage recorded";

/** One piece of the current-activity line; `title` carries the progress source. */
export interface ActivityPart { key: string; text: string; title?: string }

export interface LastCompleted {
  /** The recorded stage, or null when no completion is recorded. */
  stage: string | null;
  /** The recorded outcome, only when it qualifies the completion (not a plain success). */
  outcome: string | null;
  text: string;
}

export interface NeedsYou {
  kind: "terminal" | "ask" | "message" | "none" | "unconfirmed";
  /** The leading obligation (itemLine), or "No action needed" / "None in the last view" / "Unconfirmed". */
  text: string;
  /** How many other owner items are open. */
  more: number;
  /** The view is a retained (stale) snapshot. */
  lastKnown: boolean;
  /** Where the full question is answered; null for the terminal (itemLine already says so) and
   * for an ask the question tray does not show (not actionable: it is under Details). */
  route: string | null;
}

export interface ActivitySignals {
  state: ActivityState;
  label: string;
  stale: boolean;
  /** Idle, but `activity` still carries a live qualifier worth showing glanceably (F-034: the
   * accepted-limit / "not tracked" detail), e.g. an auto-background fallback. */
  idleDetail: boolean;
  tone: ActivityTone;
  /** A hook-observed open turn with nothing running yet (live.kind "model"); never on a retained view. */
  thinking: boolean;
  /** How long this thinking stretch has lasted ("12s"), when `thinking` and a start is known. */
  thinkingFor: string | null;
  /** A hook-observed turn with real work running (a tool, agent or worker-stage wait; never
   * "model"): verified Working, as opposed to `thinking`. Never on a retained view, never together
   * with `thinking`. */
  workingRow: boolean;
  pendingStage: string | null;
  activity: ActivityPart[];
  /** Evidence limits and the retained-view collection note. */
  evidence: string[];
  /** "Observed 4m ago" (working, background work) or "Last observed 4m ago" (a retained view), from
   * the observation source; null without a source time and for other fresh states. */
  observed: string | null;
  completed: LastCompleted;
  needs: NeedsYou;
}

/** "40s", "3m", "1h 5m" between two ISO times; null when either is missing or out of order. */
export function elapsed(since: string | null, now: string): string | null {
  if (!since) return null;
  const start = Date.parse(since);
  const end = Date.parse(now);
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return null;
  const seconds = Math.floor((end - start) / 1000);
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  return minutes < 60 ? `${minutes}m` : `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

/** A queued message is one the orchestrator has not picked up yet. */
export function queuedLine(count: number): string {
  if (count === 1) return "1 message is waiting to be picked up";
  if (count > 1) return `${count} messages are waiting to be picked up`;
  return "A message is waiting to be picked up";
}

const SUCCESS = /^(done|complete|completed|pass|passed|ok|success|succeeded)$/i;

/** The recorded completion: `stage.last_stage_completed`, else a completed progress projection.
 * Queued work, a running or returned stage, and the last reply are never a completion. No time
 * is given: the context file's update time dates the file, not the completion. */
export function lastCompleted(detail: SessionDetailView): LastCompleted {
  const progress = detail.orchestrator?.summary.progress ?? null;
  const recorded = detail.stage.last_stage_completed;
  const stage = recorded ?? (progress && progress.phase === "completed" ? progress.stage : null);
  if (!stage) return { stage: null, outcome: null, text: NO_COMPLETION };
  const status = (recorded ? detail.stage.last_stage_status : null)?.trim() || null;
  const outcome = status && !SUCCESS.test(status) ? status : null;
  return { stage, outcome, text: outcome ? `${stage} · ${outcome}` : stage };
}

/** Needs you: the leading owner item and a count, from the same ordering and text as the inbox.
 * `fallback` is used only when the orchestrator view is absent (terminal-required board rows). */
export function needsYou(detail: SessionDetailView, fallback: AwaitingOwner[] = []): NeedsYou {
  const view = detail.orchestrator;
  const items = view ? ownerItems(detail) : fallback;
  const lastKnown = view?.collection === "stale";
  const lead = items[0];
  if (lead) {
    const kind = lead.kind === "terminal" ? "terminal" : lead.kind === "ask" ? "ask" : "message";
    return { kind, text: itemLine(lead, detail), more: items.length - 1, lastKnown,
      route: kind === "message" ? "Reply in the conversation below."
        : kind === "ask" && askFor(detail, lead)?.actionable ? "Answer it in the question tray below." : null };
  }
  // Legacy/limited evidence is insufficient to characterize the owner queue, same as no
  // evidence at all (plan: "Use Unconfirmed when evidence is insufficient...").
  if (!view || view.summary.state === "unknown" || view.summary.evidence === "none" || view.summary.evidence === "legacy") {
    return { kind: "unconfirmed", text: "Unconfirmed", more: 0, lastKnown, route: null };
  }
  return { kind: "none", text: lastKnown ? "None in the last view" : "No action needed", more: 0, lastKnown, route: null };
}

function toneOf(state: ActivityState, stale: boolean): ActivityTone {
  if (stale) return "neutral";
  if (state === "queued") return "queued";
  if (state === "working" || state === "waiting_work") return "working";
  if (state === "waiting_owner" || state === "waiting_terminal") return "attention";
  return "neutral";
}

/** Everything the banner shows, for one session detail. `now` is the poll clock (the fleet's
 * generated_at): a retained (stale) detail keeps its own old generated_at, so that is only the
 * fallback. The later of the two is the comparison clock, because the detail can also come from a
 * newer tick than the fleet snapshot, and an age must never roll back. */
export function activitySignals(detail: SessionDetailView, fallback: AwaitingOwner[] = [],
  now: string | null = null): ActivitySignals {
  const clock = now !== null && Date.parse(now) > Date.parse(detail.generated_at) ? now : detail.generated_at;
  const view = detail.orchestrator;
  const completed = lastCompleted(detail);
  const needs = needsYou(detail, fallback);
  const pendingStage = detail.stage.session_pending_stage;
  if (!view) {
    return { state: "unknown", label: STATE_LABEL.unknown, stale: false, idleDetail: false, tone: "neutral", thinking: false,
      thinkingFor: null, workingRow: false, pendingStage,
      activity: [{ key: "unavailable", text: UNAVAILABLE }], evidence: [], observed: null, completed, needs };
  }
  const s = view.summary;
  const live = s.live;
  // A completed stage is history (Last completed), never the current activity.
  const progress = s.progress && s.progress.phase !== "completed" ? s.progress : null;
  const idleDetail = s.state === "idle" && /not tracked|returned, not yet picked up/i.test(live.line);
  // F-029 (regression): without real hook/pane evidence (no live record, or a live record that
  // only carries the generic placeholder), `live.line` is just the fallback line this view itself
  // computed — never prefer it over a worker/stage's own progress text when one exists.
  const genericLive = (live.observed_by === "none" || live.observed_by === "records")
    && (live.kind === "model" || live.kind === "none");
  // F-034: a generic live line that nonetheless carries the accepted-limit detail (idleDetail)
  // must still be shown, even when a stage progress text also exists to compete with it (C6).
  const preferProgress = genericLive && Boolean(progress) && !idleDetail;
  const liveState = (s.state === "working" || s.state === "waiting_work"
    || (s.state === "unknown" && live.unknown_reason !== null) || idleDetail) && !preferProgress;
  const liveLine = idleDetail
    ? live.line.replace(/^Idle(?: · last turn complete)?\.?\s*·?\s*/i, "")
    : live.line;
  const source = progress ? /\s*\(([^()]+)\)\s*$/.exec(progress.text) : null;
  const progressText = progress ? progress.text.replace(/\s*\([^()]+\)\s*$/, "") : null;
  const duration = elapsed(live.since, clock);
  const stale = view.collection === "stale";
  // Thinking needs real turn evidence (the hook), not the generic fallback line (F-029).
  const thinking = !stale && s.state === "working" && live.kind === "model" && live.observed_by === "hook"
    && liveState;
  // The mockup-approved in-thread counterpart to `thinking`: real work (a tool, agent or
  // worker-stage wait), not the model turn itself, so the two rows never show together (V1).
  const workingRow = !stale && s.state === "working" && live.kind !== "model" && live.observed_by === "hook"
    && liveState;
  // F-009: `waiting_owner` never takes the liveState branch, so the background-task note the
  // fleet card already carries in this same `live.line` must be kept here.
  const waitingBgNote = s.state === "waiting_owner" ? /· (\d+ background tasks? still running)(?=\.?$)/.exec(live.line) : null;
  const activity: ActivityPart[] = [];
  if (s.state === "queued") activity.push({ key: "queued", text: queuedLine(s.queued_count) });
  if (liveState) {
    const line = thinking ? liveLine.replace(/^Thinking or writing/, THINKING_LINE) : liveLine;
    activity.push({ key: "live", text: `${line}${duration ? ` · ${duration}` : ""}` });
  }
  else {
    if (progressText) activity.push({ key: "progress", text: progressText, title: source ? `Source: ${source[1]}` : undefined });
    if (progress && !progress.fresh) activity.push({ key: "fresh", text: "not recently confirmed" });
    if (waitingBgNote) activity.push({ key: "bg", text: waitingBgNote[1]! });
  }
  // Idle, waiting and unconfirmed views with nothing more specific keep the existing wording.
  if (activity.length === 0) activity.push({ key: "activity", text: s.activity || live.line });
  // Every qualifier is kept (C5); only the punctuation of the join changes: a part followed by
  // another (joined with " · ") never ends in its own sentence-final period (A2).
  for (let i = 0; i < activity.length - 1; i++) activity[i] = { ...activity[i]!, text: activity[i]!.text.replace(/\.$/, "") };
  const evidence: string[] = [];
  if (s.evidence !== "exact") {
    evidence.push(s.evidence === "legacy" ? "limited evidence (legacy records)" : "no orchestrator turn recorded yet");
  }
  if (stale) evidence.push(STALE_NOTE);
  // Freshness comes from the observation source; the poll time is only the comparison clock.
  const age = relativeAge(live.observed_at, clock);
  return {
    state: s.state,
    label: stale ? `Last known · ${STATE_LABEL[s.state]}` : thinking ? THINKING_LABEL : STATE_LABEL[s.state],
    stale, idleDetail, tone: toneOf(s.state, stale), thinking, thinkingFor: thinking ? duration : null, workingRow,
    pendingStage, activity, evidence,
    // The plan asks for an observation age for working / background work and for a retained view.
    observed: age && (stale || s.state === "working" || s.state === "waiting_work")
      ? `${stale ? "Last observed" : "Observed"} ${age}` : null,
    completed, needs,
  };
}

/** What assistive technology hears: only the state and the owner obligation, never ages or
 * activity text, so routine polls stay quiet. */
export function announcement(signals: ActivitySignals): string {
  const needs = `${signals.needs.text}${signals.needs.more > 0 ? ` and ${signals.needs.more} more` : ""}`;
  // Thinking and working alternate many times a turn; both are announced as "Working".
  const label = signals.thinking ? STATE_LABEL.working : signals.label;
  return `Orchestrator ${label}. Needs you: ${needs}${/[.?!]$/.test(needs) ? "" : "."}`;
}
