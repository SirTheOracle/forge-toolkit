// Pure derivations over one session's detail. Imports types only (plus the text helpers).
import type { AskCard, AwaitingOwner, SessionDetailView, TranscriptMessage } from "./types";
import { oneLine } from "./text";

export type ReplyTarget =
  | { kind: "message" }
  | { kind: "ask"; askKey: string; askId: string; worker: string | null };

export const isPaneZeroDialog = (item: AwaitingOwner) =>
  item.kind === "terminal" && item.pane_label === "pane 0";

const isOwnerItem = (item: AwaitingOwner) =>
  item.kind === "ask" || item.kind === "message" || isPaneZeroDialog(item);

export function askFor(detail: SessionDetailView, item: AwaitingOwner): AskCard | undefined {
  return item.kind === "ask" && item.ask_key
    ? detail.asks.find((ask) => ask.object_key === item.ask_key)
    : undefined;
}

/** When the owner started waiting on this item, and the basis of that time (plan §3.3). */
export function itemSince(item: AwaitingOwner, detail: SessionDetailView): { since: string | null; basis: string | null } {
  const summary = detail.orchestrator?.summary;
  if (item.kind === "ask") {
    const ask = askFor(detail, item);
    return ask ? { since: ask.emitted_at, basis: "since the question was asked" } : { since: null, basis: null };
  }
  if (item.kind === "message") {
    const at = summary?.latest_update?.occurred_at ?? null;
    return { since: at, basis: at ? "since its last reply" : null };
  }
  if (isPaneZeroDialog(item) && item.evidence === "exact") {
    const at = summary?.evidence_at ?? null;
    return { since: at, basis: at ? "since the dialog opened" : null };
  }
  return { since: null, basis: null };
}

const timeOf = (value: string | null) => {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : null;
};

/** Items the owner must answer: asks, conversational questions and pane-0 dialogs.
 * Pane-0 dialogs first, then known wait start oldest first, unknown last (stable). */
export function ownerItems(detail: SessionDetailView | undefined): AwaitingOwner[] {
  if (!detail) return [];
  const items = (detail.orchestrator?.summary.awaiting_owner ?? []).filter(isOwnerItem);
  return items
    .map((item, index) => ({ item, index, at: timeOf(itemSince(item, detail).since) }))
    .sort((a, b) => {
      const pa = isPaneZeroDialog(a.item) ? 0 : 1;
      const pb = isPaneZeroDialog(b.item) ? 0 : 1;
      if (pa !== pb) return pa - pb;
      if (a.at !== null && b.at !== null && a.at !== b.at) return a.at - b.at;
      if (a.at !== null && b.at === null) return -1;
      if (a.at === null && b.at !== null) return 1;
      return a.index - b.index;
    })
    .map((entry) => entry.item);
}

/** Terminal notices from worker panes: shown, never a reason for "Needs you" (R1). */
export function workerNotices(detail: SessionDetailView | undefined): AwaitingOwner[] {
  return (detail?.orchestrator?.summary.awaiting_owner ?? [])
    .filter((item) => item.kind === "terminal" && !isPaneZeroDialog(item));
}

export function actionableAsks(detail: SessionDetailView): AskCard[] {
  return detail.asks.filter((ask) => ask.actionable);
}

/** C13: the target is a plain message unless an actionable ask was chosen explicitly. A stored
 * choice that is no longer actionable resolves to a message, never to another ask. */
export function resolveTarget(detail: SessionDetailView, latched: string | undefined): { target: ReplyTarget; vanished: boolean } {
  if (!latched) return { target: { kind: "message" }, vanished: false };
  const ask = actionableAsks(detail).find((candidate) => candidate.object_key === latched);
  if (!ask) return { target: { kind: "message" }, vanished: true };
  return { target: { kind: "ask", askKey: ask.object_key, askId: ask.ask_id, worker: ask.worker }, vanished: false };
}

/** The one plain-language line saying what an owner item needs. */
export function itemLine(item: AwaitingOwner, detail: SessionDetailView): string {
  if (item.kind === "terminal") {
    return `Answer in the terminal: ${oneLine(item.question) || oneLine(item.text) || "a dialog is open"}`;
  }
  if (item.kind === "ask") {
    const ask = askFor(detail, item);
    return oneLine(ask?.snippet) || oneLine(ask?.question_text) || oneLine(item.question) || oneLine(item.text);
  }
  return oneLine(item.question) || oneLine(item.text);
}

export interface SummaryCells {
  working: { text: string; title?: string };
  latest: { text: string; age: string | null; note: string | null };
  waiting: { text: string; more: number; active: boolean };
}

export function summaryCells(detail: SessionDetailView): SummaryCells {
  const summary = detail.orchestrator?.summary;
  const latest = summary?.latest_update ?? null;
  const excerpt = oneLine(detail.objective_excerpt);
  const items = ownerItems(detail);
  const note = !latest ? null
    : latest.predates_open_turn ? "Sent before the work now in progress."
    : latest.legacy ? "Recovered from a legacy reply record."
    : latest.text_state !== "full" ? "Excerpt; the full message is in the conversation."
    : null;
  return {
    working: excerpt
      ? { text: excerpt, title: detail.objective_source ?? undefined }
      : { text: detail.stage.active_pipeline ?? "No pipeline running" },
    latest: {
      text: oneLine(latest?.text) || oneLine(summary?.activity) || "Status unavailable",
      age: oneLine(latest?.text) ? latest?.age ?? null : null,
      note: oneLine(latest?.text) ? note : null,
    },
    waiting: items[0]
      ? { text: itemLine(items[0], detail), more: items.length - 1, active: true }
      : { text: "Nothing right now", more: 0, active: false },
  };
}

const normalised = (value: string) => value.replace(/\s+/g, " ").trim();

/** The newest orchestrator message whose text ends with the question (F6: the hook keeps the
 * reply's tail). Truncated messages are skipped. Null when nothing matches. */
export function findAskingMessage(messages: TranscriptMessage[], item: AwaitingOwner): string | null {
  if (item.kind !== "message" || !item.question) return null;
  const question = normalised(item.question);
  if (!question) return null;
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index]!;
    if (message.role !== "orchestrator" || message.text_state === "truncated") continue;
    if (normalised(message.text).endsWith(question)) return message.message_id;
  }
  return null;
}

/** Follow new messages only when the owner is within 80px of the bottom. */
export function shouldFollow(scrollHeight: number, scrollTop: number, clientHeight: number): boolean {
  return scrollHeight - scrollTop - clientHeight <= 80;
}
