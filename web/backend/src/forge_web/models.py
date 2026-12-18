"""Typed wire contracts. Pydantic v2.

Two rules govern this file:

1. Every *unknown* is a real tri-state, never a defaulted lie. `truncated: bool | None`
   means "yes / no / the metadata was overwritten and cannot be recovered" (R10). A
   projection that cannot prove something says so; it never guesses a False.
2. No client-supplied path, cwd, pane, callback filename, executable or session name exists
   anywhere in a request model. Every target is an opaque server-issued handle (R9).
   One exception: `ProjectCreateRequest.directory` / `ProjectUpdateRequest.directory` are
   user-nominated DATA (the folder a project is saved for), never an action target. The server
   re-validates them (realpath, is a directory, is inside a git repository) before saving.
   Second exception (cc-clickable-links): `LinkCheckRequest.candidates` and
   `OpenLinkRequest.target` are TEXT copied from an orchestrator message. The server joins a
   relative one to the session's OWN root (never a client-supplied base), requires it to exist,
   and the only thing it ever launches with one is `/usr/bin/open` (`-R` for a file) with an argv
   it built itself — never a cwd, executable or option from the request (links.py).
"""

from __future__ import annotations

import enum
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .links import CANDIDATE_MAX_CHARS, CANDIDATES_MAX, TARGET_MAX_CHARS

#: Plan §7: "Validate segments/NULs, 64 KiB text limit and realpath containment".
TEXT_MAX_BYTES = 64 * 1024

#: Opaque handles issued by handles.py. `s-` session, `o-` object. Charset is deliberately
#: narrow so a handle can never be a path fragment.
HANDLE_RE = r"^[so]-[0-9a-f]{8,64}$"
REQUEST_ID_RE = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"

Handle = Annotated[str, Field(pattern=HANDLE_RE, max_length=80)]
RequestId = Annotated[str, Field(pattern=REQUEST_ID_RE)]


class Strict(BaseModel):
    """Reject unknown fields everywhere. A typo in a request body is an error, not a
    silently ignored precondition."""

    model_config = ConfigDict(extra="forbid", frozen=False)


# ── source freshness ─────────────────────────────────────────────────────────


class SourceState(str, enum.Enum):
    OK = "ok"
    STALE = "stale"                 # last-good retained; the current read failed or is old
    UNAVAILABLE = "unavailable"     # never read successfully
    OVERSIZED = "oversized"         # above the cap; explicitly NOT parsed
    MALFORMED = "malformed"         # present, readable, not parseable
    ABSENT = "absent"               # the file simply does not exist


class SourceStatus(Strict):
    key: str
    label: str
    state: SourceState
    detail: str = ""
    #: When this backend last *observed* the source. Never presented as an occurrence time.
    observed_at: str | None = None
    #: The source's own recorded timestamp, when it has one. Distinct from observed_at:
    #: plan §5 "Distinguish source heartbeat staleness from collection delay."
    source_at: str | None = None
    size_bytes: int | None = None
    read_limit_hit: bool = False


# ── identity ─────────────────────────────────────────────────────────────────


class LabelSource(str, enum.Enum):
    REGISTRY_ALIAS = "registry_alias"     # realpath(registry.path) == realpath(root)
    ROOT_BASENAME = "root_basename"


class SessionIdentity(Strict):
    key: Handle
    name: str
    root: str
    session_id: str                       # tmux `$N` — `%N` is a PANE id
    created: str                          # #{session_created}, epoch seconds, 1s resolution
    label: str
    label_source: LabelSource
    #: Repository metadata only. Explicitly NOT a claim about this physical root.
    repo_alias: str | None = None
    repo_id: str | None = None
    has_dev: bool = True
    #: Rooted in a system temp location (a test fixture); hidden from the fleet by default.
    ephemeral: bool = False
    #: Test provenance (D3): the launching checkout and tmux session a test producer stamped into
    #: this session's tmux environment (FORGE_PARENT_ROOT / FORGE_PARENT_SESSION). None = unstamped.
    parent_root: str | None = None
    parent_session: str | None = None


# ── stage projection ─────────────────────────────────────────────────────────


class PendingEntry(Strict):
    object_key: Handle
    slug: str
    stage: str
    worker: str | None = None
    timestamp: str
    parked_at: str | None = None
    parked_reason: str | None = None
    uncommitted: bool | None = None
    prompt_sha256: str | None = None


class StageFacts(Strict):
    """Every field is a separately labelled fact. Nothing here is a pipeline transition."""

    #: The web-derived field. Labelled "Session pending stage" in the UI because
    #: bin/forge-watch:909,916-927 keys closed_max_ts on (slug, stage) with NO owner binding,
    #: so this can legitimately disagree with the board and the menubar.
    session_pending_stage: str | None = None
    session_pending_source: str = ""
    current_pending: PendingEntry | None = None
    concurrent_pending: list[PendingEntry] = Field(default_factory=list)
    parked: list[PendingEntry] = Field(default_factory=list)
    #: "Running" requires supporting current worker/board evidence — never inferred from
    #: next_stage.
    running: bool = False
    running_evidence: str = ""
    #: Separate facts from the context file, never merged into the pending calculation.
    active_pipeline: str | None = None
    last_stage_completed: str | None = None
    last_stage_status: str | None = None
    last_worker: str | None = None
    next_stage_intent: str | None = None
    context_updated_at: str | None = None
    #: Board annotations, kept distinct and attributed.
    board_stages: list[str] = Field(default_factory=list)
    ambiguous: bool = False
    ambiguity_detail: str = ""
    status_excerpt: str | None = None


# ── asks ─────────────────────────────────────────────────────────────────────


class AskTextState(str, enum.Enum):
    FULL = "full"
    TRUNCATED = "truncated"
    LEGACY_EXCERPT = "legacy_excerpt"


class AskCard(Strict):
    object_key: Handle
    ask_id: str
    mode: str                              # "stage" | "session-scope"
    emitted_at: str
    slug: str | None = None
    stage: str | None = None
    worker: str | None = None
    snippet: str
    question_text: str | None = None
    text_state: AskTextState
    text_label: str
    saved_bytes: int | None = None
    full_redacted_bytes: int | None = None
    #: True only when the record's session equals this session AND emitted_at >= created.
    actionable: bool = True
    ownership_note: str = ""


# ── board ────────────────────────────────────────────────────────────────────


PromptSource = Literal["hook", "hook+screen", "screen", "unknown-screen", "notification"]
PROMPT_SOURCES = get_args(PromptSource)


class BoardItem(Strict):
    incarnation: str | None = None
    condition: str
    row_class: str
    state: str | None = None
    msg: str
    slug: str | None = None
    stage: str | None = None
    acked: bool = False
    session: str | None = None
    root: str
    label: str | None = None
    pane: str | None = None
    window: str | None = None
    pane_id: str | None = None
    source: PromptSource | None = None
    prompt_text: str | None = None


class BoardFreshness(Strict):
    """Preserved from the source, plus this backend's own collection facts. Six distinct
    numbers, because collapsing them is how "board unavailable" got shown for a healthy
    watcher (bin/forge-watch:331-352 exists for that reason)."""

    schema_name: str | None = None
    generated_at: str | None = None        # the watcher's own stamp
    heartbeat: str | None = None
    heartbeat_age_s: int | None = None
    stale: bool | None = None              # deliberately ABSENT on a busy payload
    busy: bool = False
    unavailable_reason: str | None = None
    exit_code: int | None = None
    #: This backend's facts, never conflated with the watcher's.
    last_success_at: str | None = None
    last_success_age_s: float | None = None
    last_attempt_at: str | None = None
    collection_state: Literal["ok", "busy", "stale", "unavailable", "suspended"] = "unavailable"
    next_attempt_in_s: float | None = None


# ── feed & responses ─────────────────────────────────────────────────────────


class FeedSource(str, enum.Enum):
    EVENT_LOG = "event_log"
    ATTENTION = "attention"


class FeedEntry(Strict):
    entry_id: str
    source: FeedSource
    kind: str
    #: ALWAYS an observation time. Plan §6: 'Label observation times "observed", never
    #: occurrence.' `occurred_at` is populated only from a field the writer itself stamped.
    observed_at: str
    occurred_at: str | None = None
    text: str
    slug: str | None = None
    stage: str | None = None
    session_proof: bool = False
    detail: dict[str, str] = Field(default_factory=dict)


class ResponseMetadataState(str, enum.Enum):
    MATCHED = "matched"                   # stop.<session>.json still names THIS dispatch
    LOST_OVERWRITTEN = "lost_overwritten" # a later turn replaced the LWW stop record
    NO_STOP_RECORD = "no_stop_record"


class ResponseCard(Strict):
    """R10. `bin/forge-cc-hook:452-460` writes the text to response.<dispatch-id>.txt but
    writes full_bytes/truncated/response_paths/response_dispatch_ids ONLY into the
    last-write-wins stop.<session>.json. The next turn overwrites that record, so an older
    payload can outlive its metadata. This model makes that loss explicit."""

    dispatch_id: str | None
    text: str
    #: None means UNKNOWN — the metadata was overwritten, not "not truncated".
    truncated: bool | None = None
    full_bytes: int | None = None
    metadata_state: ResponseMetadataState
    #: `full_bytes` is len(body.encode()) of the RAW body; `truncated` was decided on
    #: len(redact(body).encode()) > FORGE_CC_RESPONSE_MAX. They are NOT a before/after pair
    #: and the UI must never render them as "N of M".
    full_bytes_basis: Literal["raw_pre_redaction"] = "raw_pre_redaction"
    truncated_basis: Literal["redacted_post_redaction"] = "redacted_post_redaction"
    #: Independent of the two above: did OUR bounded read stop early?
    reader_limit_hit: bool = False
    reader_limit_bytes: int | None = None
    #: An absorbed dispatch has no dedicated file; the session reply is shown separately and
    #: attributed to the ids the stop record actually names.
    absorbed: bool = False
    attributed_dispatch_ids: list[str] = Field(default_factory=list)
    observed_at: str


# ── snapshots ────────────────────────────────────────────────────────────────


class PaneContext(Strict):
    """How full one pane's context window is, read from that agent's own status line."""

    pane: int
    label: str = Field(max_length=64)
    #: Percent of the context window USED (Codex's "N% left" is converted). None = unreadable.
    used_pct: int | None = None
    #: Token count as the agent prints it (Claude only), e.g. "91k".
    tokens: str | None = Field(default=None, max_length=16)


class WorkerActivity(Strict):
    """cc-worker-live-activity: one worker seat's live state, re-read every worker slot from a
    live witness (workers.describe)."""

    pane: int
    label: str = Field(max_length=64)
    agent: Literal["claude", "codex", "unknown"] = "unknown"
    state: Literal["working", "at_prompt", "idle", "not_running", "unconfirmed"]
    kind: Literal["turn", "background", "agents", "none"] = "none"
    reason: Literal["permission", "question", "pane_gone", "agent_exited", "unreadable",
                    "screen_unreadable"] | None = None
    line: str = Field(default="", max_length=160)
    since: str | None = None
    observed_at: str | None = None
    witness: Literal["screen", "process", "inventory", "none"] = "none"


class WorkersBlock(Strict):
    """Written ONLY by the collector's worker loop; the fast tick copies it."""

    observed_at: str | None = None
    server_now: str
    inventory_ok: bool
    seats: list[WorkerActivity] = Field(default_factory=list)


class OrchestratorActivity(Strict):
    state: Literal["queued", "working", "waiting_work", "waiting_owner", "waiting_terminal", "idle", "unknown"]
    line: str = Field(max_length=240)
    since: str | None = None
    kind: Literal["tool", "agent", "background", "worker_stage", "model", "none"] = "none"
    in_flight_count: int = 0
    observed_at: str | None = None
    observed_by: Literal["hook", "pane", "records", "none"] = "none"
    unknown_reason: Literal["pane_gone", "agent_exited", "silent", "unproved", "not_recorded", "unsupported"] | None = None
    text_as_of: str | None = None
    conversation: Literal["current", "as_of", "behind"] = "current"
    conversation_note: str = Field(default="", max_length=240)


def unknown_activity(line: str = "No exact orchestrator activity recorded yet.") -> OrchestratorActivity:
    return OrchestratorActivity(state="unknown", line=line, unknown_reason="not_recorded")


# ── initiative progress (cc-initiative-progress-bar S8) ─────────────────────


class InitiativeStep(Strict):
    """One plan item. `units_*` describe tasks inside the step: words and a non-fill progress mark
    only, never part of done/total, the fill or the ARIA numbers (S6 rule 6)."""

    id: str
    title: str = Field(max_length=120)
    state: Literal["done", "current", "unrecorded", "skipped", "todo"]
    skip_reason: str | None = None
    units_done: int
    units_total: int
    task_noun: str | None = None


class InitiativePR(Strict):
    repo: str
    number: int
    url: str | None = None
    state: Literal["open", "merged", "closed"]
    recorded_at: str


class InitiativeProgress(Strict):
    """The selected initiative's progress, derived at read time (initiative.py). Absent (None) on
    every surface when it cannot be backed by a readable plan and log (C6)."""

    slug: str
    title: str = Field(max_length=120)
    kind: Literal["build", "fix", "adhoc"]
    end_result: str = Field(default="", max_length=300)
    steps: list[InitiativeStep]
    done: int
    total: int
    #: Words only ("· k skipped"); never in the track or the ARIA numbers.
    skipped: int = 0
    current_step: str | None = None
    #: An S6 rule 9 value, or "closed".
    condition: str
    text: str = Field(max_length=300)
    #: parked, blocked, issues, pr_closed.
    attention: bool = False
    closed: bool = False
    closed_reason: str | None = None
    shown_pr: InitiativePR | None = None
    prs: list[InitiativePR] = Field(default_factory=list)
    #: The record's updated_at.
    source_at: str | None = None


class SessionCard(Strict):
    identity: SessionIdentity
    objective_excerpt: str | None = None
    objective_source: str | None = None
    stage: StageFacts
    attention_count: int = 0
    open_ask_count: int = 0
    board_items: list[BoardItem] = Field(default_factory=list)
    sources: list[SourceStatus] = Field(default_factory=list)
    partial_startup: bool = False
    pane_count: int | None = None
    #: The orchestrator Summary's own state, copied here so the fleet list and the session page
    #: can never disagree. `attention_count` counts watcher board rows, which is NOT a status.
    status: Literal["queued", "working", "waiting_work", "waiting_owner", "waiting_terminal", "idle", "unknown"] = "unknown"
    status_text: str = Field(default="", max_length=400)
    activity: OrchestratorActivity = Field(default_factory=unknown_activity)
    #: How many things the Summary says the owner must answer (asks, questions, dialogs).
    awaiting_count: int = 0
    last_update_age: str | None = Field(default=None, max_length=64)
    pane_context: list[PaneContext] = Field(default_factory=list)
    #: cc-worker-live-activity: the four worker seats, or None (not a Forge layout, older backend).
    workers: WorkersBlock | None = None
    #: cc-initiative-progress-bar: the selected initiative, or None (C6).
    initiative: InitiativeProgress | None = None


# ── projects (command-center-project-sessions) ─────────────────────────────────

#: A saved Command Center project. `p-` + 12 hex, never reused; NOT a HandleTable handle.
PROJECT_ID_RE = r"^p-[0-9a-f]{12}$"
ProjectId = Annotated[str, Field(pattern=PROJECT_ID_RE)]
#: Requested Command Center session names. No "." — tmux rewrites "." and ":" in names.
#: launch.NAME_RE is the same pattern (pinned by a test).
SESSION_NAME_RE = r"^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$"


class ProjectMember(Strict):
    session_key: Handle
    location: Literal["root", "worktree", "other"]
    #: "manual": an operator assignment for this live incarnation (Manage projects);
    #: "repo": matched by Git repository (for a test session, possibly via its parent checkout).
    source: Literal["manual", "repo"] = "repo"


class ProjectView(Strict):
    id: ProjectId
    name: str
    directory: str
    origin: Literal["seed", "user"]
    #: Live sessions in this project's repository (its directory or linked worktrees), fleet order.
    members: list[ProjectMember] = Field(default_factory=list)
    launchable: bool
    #: A hint only; `forge worktree ensure` is the authority.
    launch_blocker: str = ""


class UnassignedSession(Strict):
    session_key: Handle
    in_git: bool
    suggested_name: str | None = None          # None when not in a git repository
    suggested_directory: str | None = None     # the session's MAIN checkout, else its toplevel


class ProjectsView(Strict):
    state: Literal["ok", "unseeded", "unavailable"]
    detail: str = ""
    items: list[ProjectView] = Field(default_factory=list)
    unassigned: list[UnassignedSession] = Field(default_factory=list)
    #: Test sessions with no proven parent project (legacy, unstamped). Never offered as a project.
    unassigned_tests: list[Handle] = Field(default_factory=list)


class DirectoryEntry(Strict):
    name: str
    path: str
    is_git: bool
    is_symlink: bool


class DirectoryListing(Strict):
    """Directory NAMES only: never a file name, file contents, sizes or timestamps."""

    path: str
    parent: str | None = None
    in_git: bool
    repo_toplevel: str | None = None
    #: {"id", "name"} of the saved project that already covers this repository.
    project: dict[str, str] | None = None
    entries: list[DirectoryEntry] = Field(default_factory=list)
    truncated: bool = False
    skipped: int = 0
    shortcuts: list[dict[str, str]] = Field(default_factory=list)


class DormantSession(Strict):
    """One not-running session worktree of a project (cc-start-session-picker). Never a path."""

    #: The POST /api/spawn name (status "dormant") or the worktree folder's leaf (not_resumable).
    name: str
    #: "feat/x", "detached at a41c9e2", or None when the worktree's HEAD cannot be read.
    branch: str | None
    #: ISO-8601 UTC "YYYY-MM-DDTHH:MM:SSZ" from file times (a proxy), None when unknown.
    last_activity: str | None
    status: Literal["dormant", "not_resumable"]
    #: Set exactly when status is "not_resumable".
    reason: Literal["name_in_use", "outside_layout", "unsupported_name"] | None = None


class DormantSessions(Strict):
    """GET /api/projects/{id}/dormant-sessions. `detail` is always one of a fixed set of public
    sentences (dormant.py), never a path, an exception or YAML text. Non-ok states carry no items."""

    project_id: ProjectId
    state: Literal["ok", "unlaunchable", "tmux_unavailable", "layout_unreadable"]
    detail: str = ""
    items: list[DormantSession] = Field(default_factory=list)
    #: The collector revision whose confirmed tmux inventory decided "not running".
    inventory_revision: int = 0


def _projects_not_loaded() -> "ProjectsView":
    return ProjectsView(state="unavailable", detail="projects not loaded yet")


class UnattributedPromptRow(Strict):
    """A live pane prompt whose project root was absent from tmux inventory."""

    session: str
    pane: str
    window: str
    pane_id: str
    source: PromptSource
    prompt_text: str


class FleetSnapshot(Strict):
    revision: int
    generated_at: str
    server_instance: str
    mutations_enabled: bool
    mutations_detail: str = ""
    tmux_state: Literal["ok", "unavailable"] = "ok"
    tmux_detail: str = ""
    board: BoardFreshness
    sessions: list[SessionCard] = Field(default_factory=list)
    unattributed_prompt_rows: list[UnattributedPromptRow] = Field(default_factory=list)
    projects: ProjectsView = Field(default_factory=_projects_not_loaded)
    ended: list["EndNotice"] = Field(default_factory=list)
    ended_truncated: int = 0
    ended_listing_incomplete: bool = False


# ── orchestrator view (command-center-orchestrator-view, plan Step 4) ─────────


class TextState(str, enum.Enum):
    FULL = "full"
    TRUNCATED = "truncated"
    SNIPPET = "snippet"
    UNAVAILABLE = "unavailable"
    #: A legacy reply whose truncation metadata was overwritten (rule 1 at the top of this
    #: file: an unknown is a real state, never a defaulted "full").
    UNKNOWN = "unknown"


class TranscriptRole(str, enum.Enum):
    OWNER = "owner"
    ORCHESTRATOR = "orchestrator"
    SENDER = "sender"


class TranscriptOrigin(str, enum.Enum):
    DISPATCH = "dispatch"
    TERMINAL = "terminal"
    LEGACY = "legacy"


class DeliveryState(str, enum.Enum):
    ACCEPTED = "accepted"           # a validated prompt/turn link proves pane 0 received it
    QUEUED = "queued"               # bridge delivery succeeded; acceptance not yet proved
    UNCONFIRMED = "unconfirmed"     # staged, interrupted, ambiguous or legacy
    FAILED = "failed"               # known injection failure


class TranscriptMessage(Strict):
    message_id: str = Field(max_length=128)
    kind: Literal["message", "interim"] = "message"
    role: TranscriptRole
    sender_label: str | None = Field(default=None, max_length=64)
    text: str = ""
    text_state: TextState
    #: Writer-stamped occurrence time; None means UNKNOWN (legacy overwrite), never "now".
    occurred_at: str | None = None
    time_uncertain: bool = False
    #: A stable id tie-break never proves order; this flags items whose order is a guess.
    order_uncertain: bool = False
    turn_id: str | None = None
    dispatch_ids: list[str] = Field(default_factory=list)
    origin: TranscriptOrigin
    delivery: DeliveryState | None = None
    association: Literal["proved", "unresolved", "legacy"] = "proved"
    turn_state: Literal["working", "complete", "incomplete"] | None = None
    identity: Literal["exact", "limited"] = "exact"
    #: Opaque, lexicographically sortable; the client merges pages on message_id + sort_key.
    sort_key: str = Field(max_length=160)

    @field_validator("text")
    @classmethod
    def _bounded_text(cls, value: str) -> str:
        if len(value.encode("utf-8")) > TEXT_MAX_BYTES:
            raise ValueError("message text exceeds %d bytes" % TEXT_MAX_BYTES)
        return value


class AwaitingOwner(Strict):
    kind: Literal["message", "ask", "terminal"]
    text: str = Field(max_length=4096)
    pane_label: str | None = Field(default=None, max_length=64)
    question: str | None = Field(default=None, max_length=4096)
    options: list[Annotated[str, Field(max_length=60)]] = Field(default_factory=list, max_length=8)
    question_count: int | None = None
    tool_name: str | None = Field(default=None, max_length=64)
    command: str | None = Field(default=None, max_length=300)
    ask_key: Handle | None = None
    #: True only for a single-question, single-select pane-0 AskUserQuestion with an exact tmux
    #: identity and at least one option — the Command Center answer-terminal gate, computed
    #: once here (orchestrator.py) and never re-derived by the client.
    answerable: bool = False
    #: Opaque handle identifying this dialog instance; set only when `answerable`.
    dialog_id: Handle | None = None
    evidence: Literal["exact", "limited", "board", "record"] | PromptSource = "exact"
    detail: str = Field(default="", max_length=400)


class StageProgress(Strict):
    phase: Literal["running", "returned", "pending", "completed", "unconfirmed"]
    text: str = Field(max_length=400)
    slug: str | None = None
    stage: str | None = None
    worker: str | None = None
    started_at: str | None = None
    source_at: str | None = None
    fresh: bool = True


class LatestUpdate(Strict):
    text: str = Field(max_length=4096)
    occurred_at: str | None = None
    age: str | None = None
    text_state: TextState
    #: True while a NEWER turn is open: the UI labels this "Last completed turn".
    predates_open_turn: bool = False
    association: Literal["proved", "unresolved", "legacy"] = "proved"
    legacy: bool = False


class OrchestratorSummary(Strict):
    state: Literal["queued", "working", "waiting_work", "waiting_owner", "waiting_terminal", "idle", "unknown"]
    activity: str = Field(max_length=400)
    live: OrchestratorActivity = Field(default_factory=unknown_activity)
    progress: StageProgress | None = None
    latest_update: LatestUpdate | None = None
    awaiting_owner: list[AwaitingOwner] = Field(default_factory=list)
    queued_count: int = 0
    evidence_at: str | None = None
    fresh: bool = False
    evidence: Literal["exact", "legacy", "none"] = "none"


class TranscriptPage(Strict):
    messages: list[TranscriptMessage] = Field(default_factory=list)
    has_older: bool = False
    older_cursor: Handle | None = None
    coverage: Literal["complete", "retained", "loading"]
    coverage_note: str
    transcript_revision: str


class OrchestratorView(Strict):
    summary: OrchestratorSummary
    transcript_messages: int = 0
    transcript_coverage: Literal["complete", "retained", "loading"] = "loading"
    transcript_coverage_note: str = ""
    #: Changes only on material content/delivery/coverage changes — never on a bare poll.
    transcript_revision: str = "0" * 16
    collection: Literal["ok", "stale"] = "ok"


class SessionDetailView(Strict):
    revision: int
    generated_at: str
    identity: SessionIdentity
    objective_excerpt: str | None = None
    objective_source: str | None = None
    stage: StageFacts
    asks: list[AskCard] = Field(default_factory=list)
    board_items: list[BoardItem] = Field(default_factory=list)
    feed: list[FeedEntry] = Field(default_factory=list)
    feed_backlog: bool = False
    feed_backlog_detail: str = ""
    responses: list[ResponseCard] = Field(default_factory=list)
    sources: list[SourceStatus] = Field(default_factory=list)
    callbacks: list[PendingEntry] = Field(default_factory=list)
    #: Forward reference: AckScope is defined below, next to the other operation types, and
    #: the module ends with SessionDetailView.model_rebuild() to resolve it. Keeping the
    #: scope INSIDE the detail response is deliberate — plan §7 fixes the endpoint list, and
    #: a separate /ack-scope route would be a sixth GET the plan does not authorise.
    ack_scope: "AckScope | None" = None
    ack_scopes: dict[str, "AckScope"] = Field(default_factory=dict)
    pane_context: list[PaneContext] = Field(default_factory=list)
    #: command-center-orchestrator-view: the owner-facing Summary plus transcript revision and
    #: coverage. Dialogue is NOT carried on this two-second route (4 KiB excerpt + bounded
    #: obligations only); it is paged through GET /api/sessions/{key}/transcript. None only when
    #: the projection itself failed for this session.
    orchestrator: OrchestratorView | None = None
    #: cc-worker-live-activity: same block as the card's (one writer, the worker loop).
    workers: WorkersBlock | None = None
    #: cc-initiative-progress-bar: the selected initiative, or None (C6).
    initiative: InitiativeProgress | None = None


# ── requests ─────────────────────────────────────────────────────────────────


def _check_text(value: str) -> str:
    if "\x00" in value:
        raise ValueError("text contains a NUL byte")
    if len(value.encode("utf-8")) > TEXT_MAX_BYTES:
        raise ValueError("text exceeds %d bytes of UTF-8" % TEXT_MAX_BYTES)
    return value


class ActionEnvelope(Strict):
    """R9. Every mutation carries a client-generated request_id and the revision the
    operator was LOOKING AT. The revision is not a lock: it is the displayed state, and a
    mismatch is reported as a stale view rather than silently acting on newer truth."""

    expected_server_instance: str | None = None
    request_id: RequestId
    revision: int = Field(ge=0)


class MessageRequest(ActionEnvelope):
    text: str

    @field_validator("text")
    @classmethod
    def _text(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("message text is empty")
        return _check_text(v)


class AnswerRequest(MessageRequest):
    ask_key: Handle


class DismissRequest(ActionEnvelope):
    ask_key: Handle


class EndFact(Strict):
    state: Literal["yes", "no", "unknown"]
    detail: str = ""


class EndTracking(Strict):
    """Plan 3.6: what End will, or did, change under a tracked `.dev/`. `planned_paths` is what
    the confirmation names ("these runtime files will change"); `changed_paths` is what the
    notice names afterwards ("these runtime files changed")."""

    mode: Literal["tracked", "ignored", "unknown"]
    planned_paths: list[str] = Field(default_factory=list)
    changed_paths: list[str] = Field(default_factory=list)


class EndPreview(Strict):
    preview_token: str
    identity: dict[str, str]
    facts: dict[str, EndFact]
    will_close: list[dict[str, object]] = Field(default_factory=list)
    kept: list[str] = Field(default_factory=list)
    notice: str = ""
    tracking: EndTracking | None = None


class EndRequest(ActionEnvelope):
    preview_token: str = Field(min_length=32, max_length=128)


class EndComponent(Strict):
    name: str
    state: Literal["done", "nothing", "not_owned", "kept", "failed", "unknown", "pending"]
    detail: str = ""


class EndNotice(Strict):
    end_id: str
    end_key: Handle
    name: str
    root: str
    finished_at: str | None = None
    result: Literal["ended", "partial", "not_ended", "unknown", "refused"]
    components: list[EndComponent] = Field(default_factory=list)
    #: V2-1: is the forge_end.py/Finish process this journal names still alive, right now?
    #: A backend fact (collector._process_running), not a frontend guess from component count.
    running: bool = False
    closed: list[dict[str, object]] = Field(default_factory=list)
    next_start: dict[str, object] | None = None
    tracking: EndTracking | None = None


class ControlRequest(ActionEnvelope):
    """Pause / stop / clear context. No free text at all: the literal phrase is fixed server-side."""

    control: Literal["pause", "stop", "clear"]


class AnswerTerminalRequest(ActionEnvelope):
    """Answer a pane-0 AskUserQuestion selector from the Command Center. `dialog_id` is the
    opaque handle the client was shown on `AwaitingOwner.dialog_id`; `option_index` is
    1-based and the ONLY thing from this body that ever reaches the pane (as a literal digit,
    after server-side revalidation)."""

    dialog_id: Handle
    option_index: int = Field(ge=1, le=8)


class AckRequest(ActionEnvelope):
    #: "session" | "slug" | "root_basename" | "root". The VALUE is resolved server-side
    #: from the session identity; the client picks the breadth, never the string.
    scope: Literal["session", "slug", "root_basename", "root"]
    #: Optional pending handle for slug scope; absent selects the current active pipeline.
    slug_key: Handle | None = None


class ParkRequest(ActionEnvelope):
    pending_key: Handle
    reason: str

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        return _check_text(v)


class ResolveRequest(ActionEnvelope):
    pending_key: Handle
    note: str = ""

    @field_validator("note")
    @classmethod
    def _note(cls, v: str) -> str:
        return _check_text(v)


class SpawnRequest(ActionEnvelope):
    """Start a session in a saved PROJECT. `name` is optional: a typed name that matches an
    existing worktree resumes it (C11); without one a fresh `<project>-<n>` is generated.
    DO NOT add an optional field here without a matching `body.setdefault` in app.py's
    reconcile middleware, or every retry becomes request_id_conflict."""

    project_id: ProjectId
    name: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        import re

        if v is None:
            return None
        if not re.match(SESSION_NAME_RE, v):
            raise ValueError("Name can use letters, digits, - and _ only (no spaces or dots), "
                             "up to 64 characters, and can't start with -.")
        return v


class ProjectCreateRequest(Strict):
    """Save a project. `directory` is user-nominated data (module docstring, rule 2)."""

    name: str = Field(min_length=1, max_length=80)
    directory: str = Field(min_length=1, max_length=4096)


class ProjectUpdateRequest(Strict):
    """Rename and/or re-point a saved project. The id never changes (module docstring, rule 2)."""

    name: str = Field(min_length=1, max_length=80)
    directory: str = Field(min_length=1, max_length=4096)


class AssignmentRequest(Strict):
    """Assign a live session (the handle is in the URL) to a saved project."""

    project_id: ProjectId


# ── clickable links (cc-clickable-links) ─────────────────────────────────────


#: BACKSTOPS at 4x the real caps. The real caps (links.CANDIDATES_MAX, CANDIDATE_MAX_CHARS,
#: TARGET_MAX_CHARS) are enforced by the routes and links.py, so an ordinary over-limit request
#: gets a plain-English Problem; these stop an absurd body before it is iterated, hashed or
#: reserved in the ReceiptStore (schema errors are FastAPI 422s, as for every model here).
LinkCandidate = Annotated[str, Field(max_length=4 * CANDIDATE_MAX_CHARS)]


class LinkCheckRequest(Strict):
    """Which of these path candidates exist for this session? Read-only. The precise bounds
    (CANDIDATES_MAX candidates of at most CANDIDATE_MAX_CHARS characters) are enforced in the
    route as `not_actionable` Problems; the model only carries a 4x backstop."""

    candidates: list[LinkCandidate] = Field(max_length=4 * CANDIDATES_MAX)


class LinkCheckResponse(Strict):
    #: candidate -> "file" | "directory", or None when it names nothing on disk (C3).
    results: dict[str, Literal["file", "directory"] | None]


class OpenLinkRequest(ActionEnvelope):
    """Open one link from orchestrator text. `target` is the candidate exactly as displayed; the
    server re-validates a URL, or re-resolves a path against the session's own root, before
    launch (links.py refuses anything over its real caps in plain English; the model carries a 4x
    backstop so a huge target never reaches the ReceiptStore). Both fields are REQUIRED on
    purpose: an optional field would need a matching `body.setdefault` in app.py's reconcile
    middleware (see SpawnRequest)."""

    kind: Literal["url", "path"]
    target: str = Field(min_length=1, max_length=4 * TARGET_MAX_CHARS)


# ── operations ───────────────────────────────────────────────────────────────


class OperationState(str, enum.Enum):
    QUEUED = "queued"
    RUNNING = "running"
    EXITED = "exited"
    #: Server restarted, or the receipt aged out of the bound. The child may have completed.
    UNKNOWN = "unknown"
    #: Refused BEFORE any subprocess ran.
    REFUSED = "refused"


class OutcomeComponents(Strict):
    """Plan §7: preserve recorded/delivered/cleanup/partial components, never just rc."""

    recorded: bool | None = None
    delivered: bool | None = None
    cleanup: Literal["consumed", "noop", "failed", "not-applicable", "unknown"] | None = None
    lock_release_state: str | None = None
    finalize: Literal["ready", "deferred"] | None = None
    park_result: Literal["parked", "partial", "noop", "resolved"] | None = None
    spawn_result: Literal["spawned", "ensured", "partial", "plan", "refused_reuse",
                          "already_running"] | None = None
    #: Project launches (launch.py): the session that was started or is already running, and
    #: its physical root, so the UI can select it. None when nothing identifies one.
    launch_session: str | None = None
    launch_root: str | None = None
    worktree_resumed: bool | None = None
    branch_adopted: bool | None = None
    #: C9: what the project directory had that the new worktree does not (from the dry run).
    source_tracked_dirty: bool | None = None
    source_ahead: int | None = None
    source_untracked: int | None = None
    ack_outcome: str | None = None
    ack_applied_count: int | None = None
    end_result: Literal["ended", "partial", "not_ended", "unknown", "refused"] | None = None
    end_components: list[EndComponent] = Field(default_factory=list)
    end_id: str | None = None
    end_key: Handle | None = None
    refusal_code: str | None = None
    end_preview: EndPreview | None = None
    #: Only a delivery failure offers plain redispatch (plan §1).
    offers_redispatch: bool = False


class OperationReceipt(Strict):
    operation_id: str
    server_instance: str
    request_id: RequestId
    session_key: Handle | None = None
    action: str
    state: OperationState
    #: True when this POST reused an existing receipt rather than launching anything.
    duplicate: bool = False
    created_at: str
    finished_at: str | None = None
    rc: int | None = None
    summary: str = ""
    stdout: str = ""
    stderr: str = ""
    truncated_output: bool = False
    components: OutcomeComponents = Field(default_factory=OutcomeComponents)
    #: Carried verbatim into the UI so a restart is never rendered as success or failure.
    uncertainty: str = ""


class AckScopeRow(Strict):
    condition: str
    msg: str
    root: str
    session: str | None = None
    slug: str | None = None
    acked: bool = False
    in_fleet: bool = True


class AckScope(Strict):
    target: str
    target_kind: str
    visible: list[AckScopeRow] = Field(default_factory=list)
    outside_fleet_count: int = 0
    #: The preview is an ESTIMATE IN BOTH DIRECTIONS — ack rescans at ack time
    #: (bin/forge-watch:2340-2355), so a condition can APPEAR as well as disappear.
    #: UI copy must not say "up to N".
    estimate_note: str = (
        "Estimate only: ack rescans at ack time, so the applied count can be higher or "
        "lower than this preview."
    )
    available: bool = True
    unavailable_reason: str = ""


class Problem(Strict):
    """One error envelope for every refusal, so the UI never has to guess."""

    code: str
    detail: str
    revision: int | None = None
    #: Populated on 409 object_changed so the UI can re-point the operator at the new object.
    current_object_key: Handle | None = None
    end_preview: EndPreview | None = None


# AckScope and EndNotice are referenced before their definitions.
SessionDetailView.model_rebuild()
FleetSnapshot.model_rebuild()