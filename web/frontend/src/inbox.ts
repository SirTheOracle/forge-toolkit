// Pure inbox rules (plan §3.2, §3.3, §3.6, §3.9). No React, no fetching, no browser clock:
// "now" is always the fleet's generated_at.
import type { AwaitingOwner, BoardItem, FleetSnapshot, OperationReceipt, SessionCard, SessionDetailView } from "./types";
import { formatWait, oneLine } from "./text";
import { askFor, isPaneZeroDialog, itemLine, itemSince, ownerItems, workerNotices } from "./session";

export type InboxGroup = "needs" | "running";
export type InboxReason = "Terminal" | "Question";
type Status = NonNullable<SessionCard["status"]>;

/** The part of App's per-session intent that coverage needs. */
export interface CoverIntent {
  action: string;
  body: { [key: string]: unknown };
  receipt?: OperationReceipt;
  uncertain?: boolean;
}

export interface InboxRow {
  key: string;
  card: SessionCard;
  /** The paired detail (revision >= the fleet's), or undefined. */
  detail: SessionDetailView | undefined;
  group: InboxGroup;
  reason: InboxReason | null;
  /** Owner items from the paired detail, headline first. */
  items: AwaitingOwner[];
  since: string | null;
  wait: string | null;
  waitBasis: string | null;
  main: string;
  /** Needs-you third line, or the Running row's right-hand meta. */
  context: string;
  warning: boolean;
  more: number;
  alerts: BoardItem[];
  covered: boolean;
  /** cc-initiative-progress-bar S12 (R3): the row names an ask's own slug/stage; the initiative
   * then appears only beside its bar, never as the row's own slug. */
  attributed?: boolean;
}

export const STATE_WORD: Record<Status, string> = {
  queued: "queued",
  working: "working",
  waiting_work: "waiting on background work",
  waiting_owner: "waiting for you",
  waiting_terminal: "waiting in the terminal",
  idle: "idle",
  unknown: "unconfirmed",
};

export const statusOf = (card: SessionCard): Status => card.status ?? "unknown";

/** Never pair a card with an older detail (plan §3.1). */
export function pairDetail(_card: SessionCard, fleetRevision: number, detail: SessionDetailView | undefined): SessionDetailView | undefined {
  return detail && detail.revision >= fleetRevision ? detail : undefined;
}

/** The §3.2 decision table, first match wins. `detail` must already be paired. */
export function classify(card: SessionCard, detail: SessionDetailView | undefined): { group: InboxGroup; reason: InboxReason | null } {
  const status = statusOf(card);
  if (status === "waiting_terminal") return { group: "needs", reason: "Terminal" };            // 1
  const consulted = detail && (card.awaiting_count ?? 0) > 0 ? detail : undefined;           // guard
  const items = ownerItems(consulted);
  if (items.some(isPaneZeroDialog)) return { group: "needs", reason: "Terminal" };            // 2, 3 (C12)
  if (status === "waiting_owner") return { group: "needs", reason: "Question" };              // 4
  if (card.open_ask_count > 0) return { group: "needs", reason: "Question" };                 // 5
  if (items.some((item) => item.kind === "message")) return { group: "needs", reason: "Question" }; // 6
  return { group: "running", reason: null };                                                   // 7, 8
}

const time = (value: string | null | undefined) => {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : null;
};
const isPending = (receipt: OperationReceipt | undefined) =>
  !receipt || receipt.state === "queued" || receipt.state === "running";
const isDelivered = (receipt: OperationReceipt | undefined) =>
  Boolean(receipt && receipt.state === "exited" && receipt.components.delivered === true);

/** §3.6: is the owner's reply to this item already on its way? */
export function itemCovered(item: AwaitingOwner, intent: CoverIntent | undefined, detail: SessionDetailView | undefined, now: string): boolean {
  if (!intent || intent.uncertain || item.kind === "terminal") return false;
  const receipt = intent.receipt;
  if (item.kind === "ask") {
    return intent.action === "answer" && intent.body.ask_key === item.ask_key
      && (isPending(receipt) || isDelivered(receipt));
  }
  if (intent.action !== "message") return false;
  if (isPending(receipt)) return true;
  if (!isDelivered(receipt) || !receipt) return false;
  const since = detail ? time(itemSince(item, detail).since) : null;
  if (since !== null) {
    const sent = time(receipt.created_at);
    if (sent !== null && since <= sent) return true;
  }
  if ((detail?.orchestrator?.summary.queued_count ?? 0) > 0) return true;
  if (since === null) {
    const finished = time(receipt.finished_at ?? receipt.created_at);
    const current = time(now);
    return finished !== null && current !== null && current - finished <= 60_000;
  }
  return false;
}

export function rowCovered(row: Pick<InboxRow, "items" | "detail">, intent: CoverIntent | undefined, now: string): boolean {
  return row.items.length > 0 && row.items.every((item) => itemCovered(item, intent, row.detail, now));
}

function runningLine(card: SessionCard, detail: SessionDetailView | undefined): { main: string; warning: boolean } {
  const notice = workerNotices(detail)[0];
  if (notice) {
    const legacy = `A worker (${notice.pane_label ?? "another pane"}) is waiting for terminal permission.`;
    return { main: (notice.evidence !== "board" && notice.text) || legacy, warning: true };
  }
  // F-001: a working/waiting session's current activity, not its last FINISHED message, is the
  // row's headline — otherwise the row looks stuck on an old answer while it is still live.
  const status = statusOf(card);
  const live = status === "unknown" || status === "working" || status === "waiting_work";
  if (live && card.status_text) return { main: card.status_text, warning: false };
  const latest = oneLine(detail?.orchestrator?.summary.latest_update?.text);
  return { main: latest || card.status_text || "No activity recorded yet", warning: false };
}

function buildRow(card: SessionCard, fleet: FleetSnapshot, raw: SessionDetailView | undefined, intent: CoverIntent | undefined): InboxRow {
  const detail = pairDetail(card, fleet.revision, raw);
  const { group, reason } = classify(card, detail);
  const items = ownerItems(detail);
  const headline = items[0];
  const alerts = card.board_items.filter((item) => item.row_class === "hot" && !item.acked);
  const base = { key: card.identity.key, card, detail, group, reason, items, alerts, more: Math.max(0, items.length - 1) };
  if (group === "running") {
    const status = statusOf(card);
    // F-001: every other state prints its word in the meta slot; Working must too.
    const context = [card.stage.session_pending_stage, STATE_WORD[status]]
      .filter(Boolean).join(" · ");
    return { ...base, since: null, wait: null, waitBasis: null, context, covered: false, ...runningLine(card, detail) };
  }
  const { since, basis } = headline && detail ? itemSince(headline, detail) : { since: null, basis: null };
  const ask = headline && detail ? askFor(detail, headline) : undefined;
  const context = (ask && (ask.slug || ask.stage)
    ? [ask.slug, ask.stage]
    : [(card.initiative && card.initiative.total > 0 ? card.initiative.slug : null) ?? card.stage.active_pipeline,
      card.stage.session_pending_stage]).filter(Boolean).join(" · ") || "No pipeline running";
  const row: InboxRow = {
    ...base, since, waitBasis: basis, wait: formatWait(since, fleet.generated_at), context, warning: false,
    attributed: Boolean(ask && (ask.slug || ask.stage)),
    main: (headline && detail ? itemLine(headline, detail) : "") || card.status_text || "Waiting for you",
    covered: false,
  };
  row.covered = rowCovered(row, intent, fleet.generated_at);
  return row;
}

const byKey = (a: InboxRow, b: InboxRow) => (a.key < b.key ? -1 : a.key > b.key ? 1 : 0);

/** Needs-you rows first (known wait oldest first, unknown last, ties by key), then Running by key. */
export function buildInbox(fleet: FleetSnapshot, details: Record<string, SessionDetailView | undefined>,
  intents: Record<string, CoverIntent | undefined> = {}): InboxRow[] {
  const rows = fleet.sessions.map((card) => buildRow(card, fleet, details[card.identity.key], intents[card.identity.key]));
  const needs = rows.filter((row) => row.group === "needs").sort((a, b) => {
    const ta = time(a.since);
    const tb = time(b.since);
    if (ta !== null && tb !== null && ta !== tb) return ta - tb;
    if (ta !== null && tb === null) return -1;
    if (ta === null && tb !== null) return 1;
    return byKey(a, b);
  });
  const running = rows.filter((row) => row.group === "running").sort(byKey);
  return [...needs, ...running];
}

/** "N need you": Needs-you rows that are not covered. */
export function needCount(rows: InboxRow[]): number {
  return rows.filter((row) => row.group === "needs" && !row.covered).length;
}

/** The first uncovered Needs-you row after `from` in display order, wrapping, never `from`. */
export function nextNeedsYou(rows: InboxRow[], from: string): string | null {
  const start = rows.findIndex((row) => row.key === from);
  for (let step = 1; step <= rows.length; step += 1) {
    const row = rows[(Math.max(start, -1) + step + rows.length) % rows.length]!;
    if (row.key !== from && row.group === "needs" && !row.covered) return row.key;
  }
  return null;
}

function lastActive(row: InboxRow): number {
  const summary = row.detail?.orchestrator?.summary;
  const times = [summary?.evidence_at, summary?.latest_update?.occurred_at, row.card.stage.context_updated_at]
    .map(time).filter((value): value is number => value !== null);
  return times.length ? Math.max(...times) : Number.NEGATIVE_INFINITY;
}

/** A pending or uncertain intent: the recovery path keeps a departed session selected. */
export const intentOpen = (intent: CoverIntent | undefined) =>
  Boolean(intent && (intent.uncertain || isPending(intent.receipt)));

/** §3.9 default selection, from the coherent pair only. Null means "leave it as it is". */
export function defaultSelection(fleet: FleetSnapshot, rows: InboxRow[], stored: string | null,
  intents: Record<string, CoverIntent | undefined>): string | null {
  if (fleet.tmux_state !== "ok") return null;
  if (stored && fleet.sessions.some((card) => card.identity.key === stored)) return stored;
  if (stored && intentOpen(intents[stored])) return stored;
  const needs = rows.find((row) => row.group === "needs");
  if (needs) return needs.key;
  const running = rows.filter((row) => row.group === "running")
    .sort((a, b) => lastActive(b) - lastActive(a) || byKey(a, b));
  return running[0]?.key ?? null;
}
