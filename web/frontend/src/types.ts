// Wire types, mirroring web/backend/src/forge_web/models.py field-for-field.
//
// EVERY TRI-STATE IS `| null`, NOT A DEFAULT. `truncated: boolean | null` means
// yes / no / the metadata was overwritten and cannot be recovered (backend R10). A UI that
// coerced null to false would tell the operator a clipped response is complete.

export type SourceState =
  | "ok" | "stale" | "unavailable" | "oversized" | "malformed" | "absent";

export interface SourceStatus {
  key: string;
  label: string;
  state: SourceState;
  detail: string;
  observed_at: string | null;
  source_at: string | null;
  size_bytes: number | null;
  read_limit_hit: boolean;
}

export interface SessionIdentity {
  key: string;
  name: string;
  root: string;
  session_id: string;
  created: string;
  label: string;
  label_source: "registry_alias" | "root_basename";
  repo_alias: string | null;
  repo_id: string | null;
  has_dev: boolean;
  /** Rooted in a system temp location (a test fixture); hidden from the fleet by default. */
  ephemeral?: boolean;
  /** Test provenance stamped by its producer (FORGE_PARENT_ROOT / FORGE_PARENT_SESSION). */
  parent_root?: string | null;
  parent_session?: string | null;
}

export interface PendingEntry {
  object_key: string;
  slug: string;
  stage: string;
  worker: string | null;
  timestamp: string;
  parked_at: string | null;
  parked_reason: string | null;
  uncommitted: boolean | null;
  prompt_sha256: string | null;
}

export interface StageFacts {
  session_pending_stage: string | null;
  session_pending_source: string;
  current_pending: PendingEntry | null;
  concurrent_pending: PendingEntry[];
  parked: PendingEntry[];
  running: boolean;
  running_evidence: string;
  active_pipeline: string | null;
  last_stage_completed: string | null;
  last_stage_status: string | null;
  last_worker: string | null;
  next_stage_intent: string | null;
  context_updated_at: string | null;
  board_stages: string[];
  ambiguous: boolean;
  ambiguity_detail: string;
  status_excerpt: string | null;
}

export interface AskCard {
  object_key: string;
  ask_id: string;
  mode: string;
  emitted_at: string;
  slug: string | null;
  stage: string | null;
  worker: string | null;
  snippet: string;
  question_text: string | null;
  text_state: "full" | "truncated" | "legacy_excerpt";
  text_label: string;
  saved_bytes: number | null;
  full_redacted_bytes: number | null;
  actionable: boolean;
  ownership_note: string;
}

export type PromptSource = "hook" | "hook+screen" | "screen" | "unknown-screen" | "notification";

export interface BoardItem {
  condition: string;
  row_class: string;
  state: string | null;
  msg: string;
  slug: string | null;
  stage: string | null;
  acked: boolean;
  session: string | null;
  root: string;
  label: string | null;
  pane?: string | null;
  window?: string | null;
  pane_id?: string | null;
  source?: PromptSource | null;
  prompt_text?: string | null;
}

export interface BoardFreshness {
  schema_name: string | null;
  generated_at: string | null;
  heartbeat: string | null;
  heartbeat_age_s: number | null;
  stale: boolean | null;
  busy: boolean;
  unavailable_reason: string | null;
  exit_code: number | null;
  last_success_at: string | null;
  last_success_age_s: number | null;
  last_attempt_at: string | null;
  collection_state: "ok" | "busy" | "stale" | "unavailable" | "suspended";
  next_attempt_in_s: number | null;
}

export interface FeedEntry {
  entry_id: string;
  source: "event_log" | "attention";
  kind: string;
  observed_at: string;
  occurred_at: string | null;
  text: string;
  slug: string | null;
  stage: string | null;
  session_proof: boolean;
  detail: Record<string, string>;
}

export interface ResponseCard {
  dispatch_id: string | null;
  text: string;
  truncated: boolean | null;
  full_bytes: number | null;
  metadata_state: "matched" | "lost_overwritten" | "no_stop_record";
  full_bytes_basis: "raw_pre_redaction";
  truncated_basis: "redacted_post_redaction";
  reader_limit_hit: boolean;
  reader_limit_bytes: number | null;
  absorbed: boolean;
  attributed_dispatch_ids: string[];
  observed_at: string;
}

export interface AckScopeRow {
  condition: string;
  msg: string;
  root: string;
  session: string | null;
  slug: string | null;
  acked: boolean;
  in_fleet: boolean;
}

export interface AckScope {
  target: string;
  target_kind: string;
  visible: AckScopeRow[];
  outside_fleet_count: number;
  estimate_note: string;
  available: boolean;
  unavailable_reason: string;
}

/** How full one pane's context window is. `used_pct` is percent USED; null = unreadable. */
export interface PaneContext {
  pane: number;
  label: string;
  used_pct: number | null;
  tokens: string | null;
}

// ── cc-worker-live-activity (mirror of models.py WorkerActivity / WorkersBlock;
// test_models.py::test_workers_schema_matches_ts keeps the two in step) ──
export interface WorkerActivity {
  pane: number;
  label: string;
  agent?: "claude" | "codex" | "unknown";
  state: "working" | "at_prompt" | "idle" | "not_running" | "unconfirmed";
  kind?: "turn" | "background" | "agents" | "none";
  reason?: "permission" | "question" | "pane_gone" | "agent_exited" | "unreadable" | "screen_unreadable" | null;
  line?: string;
  since?: string | null;
  observed_at?: string | null;
  witness?: "screen" | "process" | "inventory" | "none";
}
export interface WorkersBlock {
  observed_at?: string | null;
  server_now: string;
  inventory_ok: boolean;
  seats?: WorkerActivity[];
}

// ── initiative progress (mirror of models.py InitiativeStep / InitiativePR / InitiativeProgress;
// test_models.py::test_initiative_schema_matches_ts keeps the two in step) ──
export interface InitiativeStep {
  id: string;
  title: string;
  state: "done" | "current" | "unrecorded" | "skipped" | "todo";
  skip_reason: string | null;
  /** Tasks inside the step: words and a non-fill progress mark only, never the fill. */
  units_done: number;
  units_total: number;
  task_noun: string | null;
}

export interface InitiativePR {
  repo: string;
  number: number;
  url: string | null;
  state: "open" | "merged" | "closed";
  recorded_at: string;
}

/** The selected initiative's progress. `done`/`total` are the only numbers behind the fill, the
 * "n of N" text and the ARIA value; `skipped` is words only. Null means nothing is drawn (C6). */
export interface InitiativeProgress {
  slug: string;
  title: string;
  kind: "build" | "fix" | "adhoc";
  end_result: string;
  steps: InitiativeStep[];
  done: number;
  total: number;
  skipped: number;
  current_step: string | null;
  condition: string;
  text: string;
  attention: boolean;
  closed: boolean;
  closed_reason: string | null;
  shown_pr: InitiativePR | null;
  prs: InitiativePR[];
  source_at: string | null;
}

export interface SessionCard {
  identity: SessionIdentity;
  objective_excerpt: string | null;
  objective_source: string | null;
  stage: StageFacts;
  attention_count: number;
  open_ask_count: number;
  board_items: BoardItem[];
  sources: SourceStatus[];
  partial_startup: boolean;
  pane_count: number | null;
  /** The orchestrator Summary's own state, so the list and the session page cannot disagree.
   * Optional so older fixtures still type-check; the backend always sends it. */
  status?: "queued" | "working" | "waiting_work" | "waiting_owner" | "waiting_terminal" | "idle" | "unknown";
  status_text?: string;
  activity?: OrchestratorActivity;
  /** How many things the Summary says the owner must answer. */
  awaiting_count?: number;
  last_update_age?: string | null;
  pane_context?: PaneContext[];
  /** cc-worker-live-activity: the four worker seats; null/absent renders nothing. */
  workers?: WorkersBlock | null;
  /** cc-initiative-progress-bar. Optional so older fixtures still type-check; the backend always
   * sends it (null when there is no readable selected initiative). */
  initiative?: InitiativeProgress | null;
}

/** A live session in a project's repository (its directory or a linked worktree). */
export interface ProjectMember {
  session_key: string;
  location: "root" | "worktree" | "other";
  /** "manual": assigned in Manage projects (this live incarnation); "repo": matched by repository. */
  source?: "manual" | "repo";
}

/** A saved Command Center project: a name and an existing git directory. */
export interface ProjectView {
  id: string;
  name: string;
  directory: string;
  origin: "seed" | "user";
  members: ProjectMember[];
  launchable: boolean;
  /** A hint only; `forge worktree ensure` is the authority. */
  launch_blocker: string;
}

export interface UnassignedSession {
  session_key: string;
  in_git: boolean;
  suggested_name: string | null;
  suggested_directory: string | null;
}

export interface ProjectsView {
  state: "ok" | "unseeded" | "unavailable";
  detail: string;
  items: ProjectView[];
  unassigned: UnassignedSession[];
  /** Test sessions with no proven parent project. */
  unassigned_tests?: string[];
}

/** One subfolder in the folder browser. Directory names only — never files. */
export interface DirectoryEntry {
  name: string;
  path: string;
  is_git: boolean;
  is_symlink: boolean;
}

export interface DirectoryListing {
  path: string;
  parent: string | null;
  in_git: boolean;
  repo_toplevel: string | null;
  project: { id: string; name: string } | null;
  entries: DirectoryEntry[];
  truncated: boolean;
  skipped: number;
  shortcuts: { name: string; directory: string }[];
}

/** cc-start-session-picker: mirror of models.DormantSession. Never a path. */
export interface DormantSession {
  /** The POST /api/spawn name ("dormant") or the worktree folder's leaf ("not_resumable"). */
  name: string;
  /** "feat/x", "detached at a41c9e2", or null when unreadable. */
  branch: string | null;
  /** ISO-8601 UTC from file times (a proxy); null when unknown. */
  last_activity: string | null;
  status: "dormant" | "not_resumable";
  reason: "name_in_use" | "outside_layout" | "unsupported_name" | null;
}

/** GET /api/projects/{id}/dormant-sessions. `detail` is a fixed public sentence. */
export interface DormantSessions {
  project_id: string;
  state: "ok" | "unlaunchable" | "tmux_unavailable" | "layout_unreadable";
  detail: string;
  items: DormantSession[];
  inventory_revision: number;
}

export interface UnattributedPromptRow {
  session: string;
  pane: string;
  window: string;
  pane_id: string;
  source: PromptSource;
  prompt_text: string;
}

export interface FleetSnapshot {
  revision: number;
  generated_at: string;
  server_instance: string;
  mutations_enabled: boolean;
  mutations_detail: string;
  tmux_state: "ok" | "unavailable";
  tmux_detail: string;
  board: BoardFreshness;
  sessions: SessionCard[];
  unattributed_prompt_rows?: UnattributedPromptRow[];
  projects: ProjectsView;
  ended?: EndNotice[];
  ended_truncated?: number;
  ended_listing_incomplete?: boolean;
}

export type EndState = "done" | "nothing" | "not_owned" | "kept" | "failed" | "unknown" | "pending";
export interface EndComponent { name: string; state: EndState; detail: string; }
/** Plan 3.6: `planned_paths` is what the confirmation names ("will change"); `changed_paths`
 *  is what the notice names afterwards ("changed"). Either list is empty when not applicable. */
export interface EndTracking { mode: "tracked" | "ignored" | "unknown"; planned_paths: string[]; changed_paths: string[]; }
export interface EndNotice {
  end_id: string; end_key: string; name: string; root: string; finished_at: string | null;
  result: "ended" | "partial" | "not_ended" | "unknown" | "refused";
  components: EndComponent[];
  /** V2-1: a backend fact -- is the process this journal names still alive, right now? */
  running: boolean;
  closed: Record<string, unknown>[];
  next_start: Record<string, unknown> | null; tracking: EndTracking | null;
}
export interface EndFact { state: "yes" | "no" | "unknown"; detail: string; }
export interface EndPreview {
  preview_token: string; identity: Record<string, string>; facts: Record<string, EndFact>;
  will_close: Record<string, unknown>[]; kept: string[]; notice: string; tracking: EndTracking | null;
}

export interface SessionDetailView {
  revision: number;
  pane_context?: PaneContext[];
  generated_at: string;
  identity: SessionIdentity;
  objective_excerpt: string | null;
  objective_source: string | null;
  stage: StageFacts;
  asks: AskCard[];
  board_items: BoardItem[];
  feed: FeedEntry[];
  feed_backlog: boolean;
  feed_backlog_detail: string;
  responses: ResponseCard[];
  sources: SourceStatus[];
  callbacks: PendingEntry[];
  ack_scope: AckScope | null;
  ack_scopes?: Record<string, AckScope>;
  /** command-center-orchestrator-view. Optional like ack_scopes so older fixtures still type-check;
   * the backend always sends it (null only when the projection failed). */
  orchestrator?: OrchestratorView | null;
  /** cc-worker-live-activity: same block as the card's. */
  workers?: WorkersBlock | null;
  /** cc-initiative-progress-bar: same value as the card's. */
  initiative?: InitiativeProgress | null;
}

// ── orchestrator view (mirror of web/backend/src/forge_web/models.py) ─────────
export type TextState = "full" | "truncated" | "snippet" | "unavailable" | "unknown";
export type DeliveryState = "accepted" | "queued" | "unconfirmed" | "failed";

export interface TranscriptMessage {
  message_id: string;
  kind: "message" | "interim";
  role: "owner" | "orchestrator" | "sender";
  sender_label: string | null;
  text: string;
  text_state: TextState;
  occurred_at: string | null;
  time_uncertain: boolean;
  order_uncertain: boolean;
  turn_id: string | null;
  dispatch_ids: string[];
  origin: "dispatch" | "terminal" | "legacy";
  delivery: DeliveryState | null;
  association: "proved" | "unresolved" | "legacy";
  turn_state: "working" | "complete" | "incomplete" | null;
  identity: "exact" | "limited";
  sort_key: string;
}

export interface AwaitingOwner {
  kind: "message" | "ask" | "terminal";
  text: string;
  pane_label: string | null;
  question: string | null;
  options: string[];
  question_count: number | null;
  tool_name: string | null;
  command: string | null;
  ask_key: string | null;
  answerable: boolean;
  dialog_id: string | null;
  evidence: "exact" | "limited" | "board" | "record" | PromptSource;
  detail: string;
}

export interface StageProgress {
  phase: "running" | "returned" | "pending" | "completed" | "unconfirmed";
  text: string;
  slug: string | null;
  stage: string | null;
  worker: string | null;
  started_at: string | null;
  source_at: string | null;
  fresh: boolean;
}

export interface LatestUpdate {
  text: string;
  occurred_at: string | null;
  age: string | null;
  text_state: TextState;
  predates_open_turn: boolean;
  association: "proved" | "unresolved" | "legacy";
  legacy: boolean;
}

export interface OrchestratorActivity {
  state: "queued" | "working" | "waiting_work" | "waiting_owner" | "waiting_terminal" | "idle" | "unknown";
  line: string;
  since: string | null;
  kind: "tool" | "agent" | "background" | "worker_stage" | "model" | "none";
  in_flight_count: number;
  observed_at: string | null;
  observed_by: "hook" | "pane" | "records" | "none";
  unknown_reason: "pane_gone" | "agent_exited" | "silent" | "unproved" | "not_recorded" | "unsupported" | null;
  text_as_of: string | null;
  conversation: "current" | "as_of" | "behind";
  conversation_note: string;
}

export interface OrchestratorSummary {
  state: "queued" | "working" | "waiting_work" | "waiting_owner" | "waiting_terminal" | "idle" | "unknown";
  activity: string;
  live: OrchestratorActivity;
  progress: StageProgress | null;
  latest_update: LatestUpdate | null;
  awaiting_owner: AwaitingOwner[];
  queued_count: number;
  evidence_at: string | null;
  fresh: boolean;
  evidence: "exact" | "legacy" | "none";
}

export interface TranscriptPage {
  messages: TranscriptMessage[];
  has_older: boolean;
  older_cursor: string | null;
  coverage: "complete" | "retained" | "loading";
  coverage_note: string;
  transcript_revision: string;
}

export interface OrchestratorView {
  summary: OrchestratorSummary;
  transcript_messages: number;
  transcript_coverage: "complete" | "retained" | "loading";
  transcript_coverage_note: string;
  transcript_revision: string;
  collection: "ok" | "stale";
}

export interface OutcomeComponents {
  recorded: boolean | null;
  delivered: boolean | null;
  cleanup: "consumed" | "noop" | "failed" | "not-applicable" | "unknown" | null;
  lock_release_state: string | null;
  finalize: "ready" | "deferred" | null;
  park_result: "parked" | "partial" | "noop" | "resolved" | null;
  spawn_result: "spawned" | "ensured" | "partial" | "plan" | "refused_reuse" | "already_running" | null;
  /** Project launches: the session started (or already running) and its root, for selection. */
  launch_session?: string | null;
  launch_root?: string | null;
  worktree_resumed?: boolean | null;
  branch_adopted?: boolean | null;
  /** C9: what the project directory had that the new worktree does not. */
  source_tracked_dirty?: boolean | null;
  source_ahead?: number | null;
  source_untracked?: number | null;
  ack_outcome: string | null;
  ack_applied_count: number | null;
  refusal_code?: string | null;
  end_preview?: EndPreview | null;
  end_result?: "ended" | "partial" | "not_ended" | "unknown" | "refused" | null;
  end_components?: EndComponent[];
  end_id?: string | null;
  end_key?: string | null;
  offers_redispatch: boolean;
}

export interface OperationReceipt {
  operation_id: string;
  server_instance: string;
  request_id: string;
  session_key: string | null;
  action: string;
  state: "queued" | "running" | "exited" | "unknown" | "refused";
  duplicate: boolean;
  created_at: string;
  finished_at: string | null;
  rc: number | null;
  summary: string;
  stdout: string;
  stderr: string;
  truncated_output: boolean;
  components: OutcomeComponents;
  uncertainty: string;
}

/** cc-clickable-links: mirror of models.LinkCheckResponse. */
export type PathKind = "file" | "directory";
export interface LinkCheckResponse {
  results: Record<string, PathKind | null>;
}

export interface Problem {
  code: string;
  detail: string;
  revision: number | null;
  current_object_key: string | null;
  end_preview?: EndPreview | null;
}