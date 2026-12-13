// Shared, fully typed factories for unit tests. Not imported by application code.
import type {
  AskCard, AwaitingOwner, FleetSnapshot, InitiativeProgress, InitiativeStep, OperationReceipt, OrchestratorView,
  SessionCard, SessionDetailView, StageFacts, TranscriptMessage,
} from "./types";

export const NOW = "2026-12-04T12:00:00Z";

export function stageFacts(over: Partial<StageFacts> = {}): StageFacts {
  return { session_pending_stage: null, session_pending_source: "", current_pending: null, concurrent_pending: [],
    parked: [], running: false, running_evidence: "", active_pipeline: null, last_stage_completed: null,
    last_stage_status: null, last_worker: null, next_stage_intent: null, context_updated_at: null, board_stages: [],
    ambiguous: false, ambiguity_detail: "", status_excerpt: null, ...over };
}

export function initiativeStep(id: string, state: InitiativeStep["state"], over: Partial<InitiativeStep> = {}): InitiativeStep {
  return { id, title: id.charAt(0).toUpperCase() + id.slice(1), state, skip_reason: state === "skipped" ? "started at fix-code" : null,
    units_done: 0, units_total: 0, task_noun: null, ...over };
}

/** cc-initiative-progress-bar: by default a quick fix scaffolded at fix-code — four skipped template
 * steps that take no width, three counted (fix done, fix-qa current, pr todo): 1 of 3. */
export function makeInitiative(over: Partial<InitiativeProgress> = {}): InitiativeProgress {
  return { slug: "qf", title: "Quick fix", kind: "fix", end_result: "",
    steps: [initiativeStep("reproduce", "skipped"), initiativeStep("investigate", "skipped"), initiativeStep("plan", "skipped"),
      initiativeStep("plan-review", "skipped"), initiativeStep("fix", "done"), initiativeStep("fix-qa", "current"),
      initiativeStep("pr", "todo", { title: "Pull request" })],
    done: 1, total: 3, skipped: 4, current_step: "fix-qa", condition: "running", text: "Fix-qa", attention: false,
    closed: false, closed_reason: null, shown_pr: null, prs: [], source_at: null, ...over };
}

export function makeCard(key: string, over: Partial<SessionCard> = {}): SessionCard {
  return { identity: { key, name: key, root: `/p/${key}`, session_id: "$1", created: "1700000000", label: key,
      label_source: "root_basename", repo_alias: null, repo_id: null, has_dev: true },
    objective_excerpt: null, objective_source: null, stage: stageFacts(), attention_count: 0, open_ask_count: 0,
    board_items: [], sources: [], partial_startup: false, pane_count: 1, status: "working", status_text: "Working.",
    awaiting_count: 0, last_update_age: null, ...over };
}

export function orchestrator(summary: Partial<OrchestratorView["summary"]> = {}, extra: Partial<OrchestratorView> = {}): OrchestratorView {
  const state = summary.state ?? "working";
  const activity = summary.activity ?? "Working.";
  const live = summary.live ?? { state, line: activity, since: null, kind: "none" as const, in_flight_count: 0,
    observed_at: null, observed_by: "records" as const, unknown_reason: null, text_as_of: null,
    conversation: "current" as const, conversation_note: "" };
  return { summary: { state, activity, live, progress: null, latest_update: null, awaiting_owner: [],
      queued_count: 0, evidence_at: null, fresh: true, evidence: "exact", ...summary },
    transcript_messages: 0, transcript_coverage: "complete", transcript_coverage_note: "Beginning of this session.",
    transcript_revision: "r1", collection: "ok", ...extra };
}

export function makeDetail(key: string, over: Partial<SessionDetailView> = {}): SessionDetailView {
  const card = makeCard(key);
  return { revision: 1, generated_at: NOW, identity: card.identity, objective_excerpt: null, objective_source: null,
    stage: stageFacts(), asks: [], board_items: [], feed: [], feed_backlog: false, feed_backlog_detail: "",
    responses: [], sources: [], callbacks: [], ack_scope: null, orchestrator: orchestrator(), ...over };
}

export function awaiting(kind: AwaitingOwner["kind"], over: Partial<AwaitingOwner> = {}): AwaitingOwner {
  return { kind, text: "Waiting for you.", pane_label: kind === "terminal" ? "pane 0" : null, question: "Which table?",
    options: [], question_count: null, tool_name: null, command: null, ask_key: null,
    answerable: false, dialog_id: null,
    evidence: kind === "terminal" ? "exact" : "record", detail: "", ...over };
}

export function makeAsk(key: string, over: Partial<AskCard> = {}): AskCard {
  return { object_key: key, ask_id: `ask-${key}`, mode: "stage", emitted_at: "2026-12-04T11:00:00Z", slug: "alpha",
    stage: "coding", worker: "codex-a", snippet: "Choose a path", question_text: "Choose a path\n1. a\n2. b",
    text_state: "full", text_label: "Saved question", saved_bytes: 10, full_redacted_bytes: 10, actionable: true,
    ownership_note: "", ...over };
}

export function makeFleet(sessions: SessionCard[], over: Partial<FleetSnapshot> = {}): FleetSnapshot {
  return { revision: 1, generated_at: NOW, server_instance: "instance", mutations_enabled: true, mutations_detail: "",
    tmux_state: "ok", tmux_detail: "", board: { schema_name: null, generated_at: null, heartbeat: null,
      heartbeat_age_s: null, stale: false, busy: false, unavailable_reason: null, exit_code: 0, last_success_at: NOW,
      last_success_age_s: 1, last_attempt_at: NOW, collection_state: "ok", next_attempt_in_s: 1 },
    sessions, projects: { state: "ok", detail: "", items: [], unassigned: [] }, ...over };
}

export function makeReceipt(over: Partial<OperationReceipt> = {}): OperationReceipt {
  return { operation_id: "instance:1", server_instance: "instance", request_id: "rid", session_key: "a", action: "message",
    state: "exited", duplicate: false, created_at: "2026-12-04T11:50:00Z", finished_at: "2026-12-04T11:59:30Z", rc: 0,
    summary: "Delivered to pane 0.", stdout: "", stderr: "", truncated_output: false,
    components: { recorded: null, delivered: true, cleanup: null, lock_release_state: null, finalize: null,
      park_result: null, spawn_result: null, ack_outcome: null, ack_applied_count: null, offers_redispatch: false },
    uncertainty: "", ...over };
}

export function makeMessage(id: string, role: TranscriptMessage["role"], text: string, over: Partial<TranscriptMessage> = {}): TranscriptMessage {
  return { message_id: id, kind: "message", role, sender_label: null, text, text_state: "full", occurred_at: "2026-12-04T11:30:00Z",
    time_uncertain: false, order_uncertain: false, turn_id: null, dispatch_ids: [], origin: "terminal", delivery: null,
    association: "proved", turn_state: "complete", identity: "exact", sort_key: id, ...over };
}
