import type { EndComponent } from "./types";

/** Names what a `will_close` row (the confirmation, EndSession.tsx) or a `closed` row (the
 *  notice, EndNotices.tsx, V-4) is losing: an open-ask row (carries `question_snippet`/
 *  `ask_id`) by its question text plus slug/stage/worker, an in-flight-work row (carries
 *  `kind`) by kind/slug/stage/worker. Falls back to a safe default for any other shape. Shared
 *  so "Closed work" can never regress to a bare slug on one surface while the other is fixed. */
export function willCloseLabel(row: Record<string, unknown>): string {
  const slug = row.slug ? String(row.slug) : null;
  const stage = row.stage ? String(row.stage) : null;
  const worker = row.worker ? String(row.worker) : null;
  const where = [slug, stage].filter(Boolean).join("/");
  if ("question_snippet" in row || "ask_id" in row) {
    const question = String(row.question_snippet ?? "").trim();
    const parts = ["Open question", where && `on ${where}`, worker && `from ${worker}`].filter(Boolean);
    return parts.join(" ") + (question ? `: ${question}` : "");
  }
  if ("kind" in row) {
    const kind = String(row.kind ?? "work");
    const label = kind.charAt(0).toUpperCase() + kind.slice(1);
    const parts = [label, where, worker && `worker ${worker}`].filter(Boolean);
    return parts.join(" — ");
  }
  return String(row.label ?? row.slug ?? row.kind ?? "work item");
}

/** V-1: every journal component (`lib/forge_end.py`'s fixed 12 names), owner-readable. */
const COMPONENT_LABEL: Record<string, string> = {
  identity: "identity", tmux: "session", processes: "pane processes", broker: "broker",
  deliveries: "broker deliveries", infra_lock: "project lock", pending_work: "pending work",
  attention: "alerts and asks", session_files: "session files", worktree: "worktree",
  verify: "verification", session_actions: "earlier actions",
};
export function componentLabel(name: string): string {
  return COMPONENT_LABEL[name] ?? name.replaceAll("_", " ");
}

const STATE_LABEL: Record<string, string> = {
  done: "done", nothing: "nothing to do", not_owned: "left (owned elsewhere)", kept: "kept",
  failed: "failed", unknown: "could not check", pending: "still running",
};
export function componentStateLabel(state: string): string {
  return STATE_LABEL[state] ?? state;
}

/** Plan 3.10: a clean End is settled only once every one of these has been written; while any
 *  is missing, the run is still in progress (V-2) and nothing here is a stalled failure. */
export const END_COMPONENT_NAMES = [
  "identity", "worktree", "session_actions", "tmux", "processes", "deliveries", "broker",
  "infra_lock", "pending_work", "attention", "session_files", "verify",
];
export function endInProgress(components: EndComponent[]): boolean {
  const have = new Set(components.map((c) => c.name));
  return !END_COMPONENT_NAMES.every((name) => have.has(name));
}

/** V-3: the few fact keys that read as developer identifiers, not owner copy. Anything else
 *  keeps its underscore-to-space spelling (already plain English: "open questions", "worker
 *  mid stage", "pipeline running", "uncommitted changes"). */
const FACT_LABEL: Record<string, string> = {
  dev_tracked: "tracks .dev/", infra_lock_held: "project lock held",
  parked_or_blocked: "parked or blocked work",
};
export function factLabel(key: string): string {
  return FACT_LABEL[key] ?? key.replaceAll("_", " ");
}
