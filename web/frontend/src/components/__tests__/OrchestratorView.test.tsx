import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";
import * as api from "../../api";
import { QuestionTray } from "../ActionCards";
import { ActivityBanner, OpenItems, TranscriptPanel } from "../OrchestratorView";
import SessionDetail from "../SessionDetail";
import type {
  AwaitingOwner, BoardItem, OperationReceipt, OrchestratorView, SessionDetailView, TranscriptMessage, TranscriptPage,
} from "../../types";

vi.mock("../../api", async () => {
  const actual = await vi.importActual<typeof api>("../../api");
  return { ...actual, getTranscript: vi.fn() };
});

const stage = { session_pending_stage: null, session_pending_source: "", current_pending: null,
  concurrent_pending: [], parked: [], running: false, running_evidence: "", active_pipeline: "alpha",
  last_stage_completed: null, last_stage_status: null, last_worker: null, next_stage_intent: null,
  context_updated_at: null, board_stages: [], ambiguous: false, ambiguity_detail: "", status_excerpt: null };

function orch(summary: Partial<OrchestratorView["summary"]> = {}, extra: Partial<OrchestratorView> = {}): OrchestratorView {
  const state = summary.state ?? "idle";
  const activity = summary.activity ?? "Idle · last turn complete.";
  const live = summary.live ?? { state, line: activity, since: null, kind: "none" as const, in_flight_count: 0,
      observed_at: null, observed_by: "records", unknown_reason: null, text_as_of: null,
      conversation: "current" as const, conversation_note: "" };
  return { summary: { state, activity,
    progress: null, latest_update: null, awaiting_owner: [], queued_count: 0,
    evidence_at: null, fresh: true, evidence: "exact", ...summary, live },
    transcript_messages: 2, transcript_coverage: "complete", transcript_coverage_note: "Beginning of this session.",
    transcript_revision: "r1", collection: "ok", ...extra };
}

function detail(over: Partial<SessionDetailView> = {}): SessionDetailView {
  return { revision: 1, generated_at: "t",
    identity: { key: "s-1", name: "forge-x", root: "/p/a", session_id: "$4", created: "1700000000", label: "a",
                label_source: "root_basename", repo_alias: null, repo_id: null, has_dev: true },
    objective_excerpt: "Build it", objective_source: "Source excerpt", stage, asks: [], board_items: [], feed: [],
    feed_backlog: false, feed_backlog_detail: "", responses: [], sources: [], callbacks: [], ack_scope: null,
    orchestrator: orch(), ...over } as SessionDetailView;
}

function msg(id: string, role: TranscriptMessage["role"], text: string, extra: Partial<TranscriptMessage> = {}): TranscriptMessage {
  return { message_id: id, kind: "message", role, sender_label: null, text, text_state: "full", occurred_at: "2026-09-14T10:00:00Z",
    time_uncertain: false, order_uncertain: false, turn_id: null, dispatch_ids: [], origin: "terminal",
    delivery: null, association: "proved", turn_state: "complete", identity: "exact", sort_key: id, ...extra };
}

function pageOf(messages: TranscriptMessage[], extra: Partial<TranscriptPage> = {}): TranscriptPage {
  return { messages, has_older: false, older_cursor: null, coverage: "complete",
           coverage_note: "Beginning of this session.", transcript_revision: "r1", ...extra };
}

function wrap(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

function receipt(action: string, requestId = "req-1"): OperationReceipt {
  return { operation_id: "i:1", server_instance: "i", request_id: requestId, session_key: "s-1", action,
    state: "exited", duplicate: false, created_at: "t", finished_at: "t", rc: 0, summary: `${action} outcome`,
    stdout: "", stderr: "", truncated_output: false,
    components: { recorded: null, delivered: true, cleanup: null, lock_release_state: null, finalize: null,
                  park_result: null, spawn_result: null, ack_outcome: null, ack_applied_count: null,
                  offers_redispatch: false }, uncertainty: "" };
}

const terminal = (over: Partial<AwaitingOwner> = {}): AwaitingOwner => ({ kind: "terminal", text: "The orchestrator is asking in the terminal: Pick?",
  pane_label: "pane 0", question: "Pick?", options: ["A", "B"], question_count: 2, tool_name: "AskUserQuestion",
  command: null, ask_key: null, answerable: false, dialog_id: null,
  evidence: "exact", detail: "Answer in the terminal.", ...over });

const ask = { object_key: "o-" + "a".repeat(32), ask_id: "ask-1", mode: "stage", emitted_at: "t", slug: "s",
  stage: "coding", worker: null, snippet: "Which option?", question_text: "Which option?", text_state: "full" as const,
  text_label: "Saved question", saved_bytes: 1, full_redacted_bytes: 1, actionable: true, ownership_note: "" };

const openItems = (d: SessionDetailView, extra: Partial<Parameters<typeof OpenItems>[0]> = {}) =>
  render(<OpenItems detail={d} matched={new Set()} {...extra} />);

beforeEach(() => { vi.resetAllMocks(); window.sessionStorage.clear(); });

const banner = (d: SessionDetailView) => render(<ActivityBanner detail={d} open />);
const q = (container: HTMLElement, selector: string) => container.querySelector(selector) as HTMLElement;

// command-center-activity-banner: the former StageLine/SummaryStrip cases, run against the adapted
// derivation that now feeds the banner (C5). Each keeps its original inputs and qualifiers; only
// the place a fact is shown moved (state line -> .activity-state, activity -> .activity-now,
// evidence and collection limits -> .activity-evidence, the latest reply -> Details).
describe("ActivityBanner (the StageLine rules)", () => {
  it("renders state, stage and live activity as TEXT, never HTML, and leaves the latest reply out", () => {
    const d = detail({ generated_at: "2026-09-14T10:00:40Z", stage: { ...stage, session_pending_stage: "coding" },
      orchestrator: orch({ state: "working", activity: "Running a command: pytest -q",
      live: { ...orch().summary.live, state: "working", line: "Running a command: pytest -q",
              since: "2026-09-14T10:00:00Z", kind: "tool" },
      progress: { phase: "running", text: "coding is running for alpha on codex-a · started 3m ago (context file)", slug: "alpha",
                  stage: "coding", worker: "codex-a", started_at: null, source_at: null, fresh: false },
      latest_update: { text: "<b>bold</b> result", occurred_at: null, age: "1m ago", text_state: "full",
                       predates_open_turn: false, association: "proved", legacy: false } }) });
    const { container } = banner(d);
    expect(screen.getByRole("region", { name: "Orchestrator activity" })).toBeInTheDocument();
    expect(screen.getByText("Working")).toBeInTheDocument();
    expect(screen.getByText(/Running a command: pytest -q · 40s$/)).toBeInTheDocument();
    expect(screen.queryByText(/coding is running/)).toBeNull();
    expect(container.textContent).not.toContain("bold");                  // the reply is in the transcript and Details
    expect(container.querySelector("b")).toBeNull();
  });

  it("F-029 (regression): without real hook evidence, keeps the stage's own progress text instead of the generic fallback line", () => {
    const d = detail({ stage: { ...stage, session_pending_stage: "coding" }, orchestrator: orch({
      state: "working", activity: "Working on your request.",
      live: { ...orch().summary.live, state: "working", line: "Working on your request.",
              kind: "none", observed_by: "none" },
      progress: { phase: "pending", text: "coding is pending · running status unconfirmed.", slug: "alpha",
                  stage: "coding", worker: null, started_at: null, source_at: null, fresh: false } }) });
    const { container } = banner(d);
    expect(screen.getByText("Working")).toBeInTheDocument();
    expect(container.textContent).toContain("coding is pending");
    expect(container.textContent).not.toContain("Working on your request.");
  });

  it("a genuinely hook-tracked turn with no open tool keeps saying so even when a stage is also pending", () => {
    const d = detail({ stage: { ...stage, session_pending_stage: "coding" }, orchestrator: orch({
      state: "working", activity: "Thinking or writing",
      live: { ...orch().summary.live, state: "working", line: "Thinking or writing",
              kind: "model", observed_by: "hook" },
      progress: { phase: "pending", text: "coding is pending · running status unconfirmed.", slug: "alpha",
                  stage: "coding", worker: null, started_at: null, source_at: null, fresh: false } }) });
    const { container } = banner(d);
    expect(container.textContent).toContain("Planning the next step or writing a reply");
    expect(container.textContent).not.toContain("coding is pending");
  });

  // Thinking: a hook-observed open turn with nothing running yet is shown apart from work.
  const thinkingOrch = (over: Partial<OrchestratorView["summary"]["live"]> = {}, extra: Partial<OrchestratorView> = {}) =>
    orch({ state: "working", activity: "Thinking or writing",
      live: { ...orch().summary.live, state: "working", line: "Thinking or writing", kind: "model",
              observed_by: "hook", since: "2026-09-14T10:00:00Z", ...over } }, extra);

  it("thinking is labelled Thinking with animated dots in place of the work icon, and is announced as Working", () => {
    const { container } = banner(detail({ generated_at: "2026-09-14T10:00:12Z", orchestrator: thinkingOrch() }));
    expect(q(container, ".activity-banner")).toHaveAttribute("data-thinking", "true");
    expect(q(container, ".activity-banner")).toHaveAttribute("data-state", "working");
    expect(q(container, ".activity-label")).toHaveTextContent(/^Thinking$/);
    expect(q(container, ".activity-now")).toHaveTextContent(/^Planning the next step or writing a reply · 12s$/);
    expect(q(container, ".activity-orb .thinking-dots")).toHaveAttribute("aria-hidden", "true");
    expect(container.querySelector(".activity-orb svg")).toBeNull();
    expect(screen.getByRole("status")).toHaveTextContent(/^Orchestrator Working\. /);
  });

  it("thinking keeps the backend's qualifiers", () => {
    const { container } = banner(detail({ orchestrator: thinkingOrch({ since: null,
      line: "Thinking or writing · also waiting for your reply" }) }));
    expect(q(container, ".activity-now")).toHaveTextContent(/^Planning the next step or writing a reply · also waiting for your reply$/);
  });

  it("a running tool, a retained view and a turn without hook evidence are never shown as thinking", () => {
    const tool = banner(detail({ orchestrator: thinkingOrch({ kind: "tool", line: "Running a command: npm test" }) }));
    expect(q(tool.container, ".activity-banner")).not.toHaveAttribute("data-thinking");
    expect(q(tool.container, ".activity-label")).toHaveTextContent(/^Working$/);
    expect(tool.container.querySelector(".thinking-dots")).toBeNull();
    tool.unmount();
    const stale = banner(detail({ orchestrator: thinkingOrch({}, { collection: "stale" }) }));
    expect(q(stale.container, ".activity-banner")).not.toHaveAttribute("data-thinking");
    expect(q(stale.container, ".activity-label")).toHaveTextContent(/^Last known · Working$/);
    stale.unmount();
    const records = banner(detail({ orchestrator: thinkingOrch({ observed_by: "records" }) }));
    expect(q(records.container, ".activity-banner")).not.toHaveAttribute("data-thinking");
    expect(q(records.container, ".activity-label")).toHaveTextContent(/^Working$/);
  });

  it("states limited evidence as a qualifier (the reply's own notes moved to Details)", () => {
    const d = detail({ orchestrator: orch({ evidence: "legacy", latest_update: { text: "old", occurred_at: null, age: null,
      text_state: "truncated", predates_open_turn: true, association: "proved", legacy: false } }) });
    const { container } = banner(d);
    expect(q(container, ".activity-evidence")).toHaveTextContent("limited evidence (legacy records)");
    expect(screen.queryByText("Sent before the work now in progress.")).toBeNull();
  });

  it("F-009: a waiting-for-you line keeps the background-task note the fleet card already carries", () => {
    const d = detail({ orchestrator: orch({ state: "waiting_owner", activity: "Which path? · 2 background tasks still running.",
      live: { ...orch().summary.live, state: "waiting_owner", line: "Which path? · 2 background tasks still running." } }) });
    banner(d);
    expect(screen.getByText("Waiting for you")).toBeInTheDocument();
    expect(screen.getByText(/2 background tasks still running/)).toBeInTheDocument();
  });

  it("F-036: the waiting-for-you background note is its own readable activity line, with no dangling dot", () => {
    const d = detail({ stage: { ...stage, session_pending_stage: null }, orchestrator: orch({
      state: "waiting_owner", activity: "Waiting for your reply · 1 background task still running.",
      live: { ...orch().summary.live, state: "waiting_owner",
              line: "Waiting for your reply · 1 background task still running." } }) });
    const { container } = banner(d);
    expect(q(container, ".activity-label")).toHaveTextContent(/^Waiting for you$/);
    expect(q(container, ".activity-now")).toHaveTextContent(/^1 background task still running$/);
  });

  it("puts the state and pending stage above the wrapping activity, keeping every qualifier", () => {
    // Before: one line ending "… · limited evidence (legacy records) · collection deferred; showing
    // the last good view". The banner keeps every qualifier but splits activity from evidence, and
    // a retained (stale) view is now labelled Last known (Required behavior, freshness row).
    const d = detail({ stage: { ...stage, session_pending_stage: "coding" }, orchestrator: orch({ state: "queued",
      evidence: "legacy", progress: { phase: "running", text: "coding is running for alpha on claude-sonnet · started 3m ago (context file)",
        slug: "alpha", stage: "coding", worker: "claude-sonnet", started_at: null, source_at: null, fresh: false } }, { collection: "stale" }) });
    const { container } = banner(d);
    expect(q(container, ".activity-label")).toHaveTextContent(/^Last known · Queued$/);
    expect(q(container, ".activity-pending")).toHaveTextContent("coding");
    expect(q(container, ".activity-now")).toHaveTextContent(
      /^A message is waiting to be picked up · coding is running for alpha on claude-sonnet · started 3m ago · not recently confirmed$/);
    expect(q(container, ".activity-evidence")).toHaveTextContent(
      /^limited evidence \(legacy records\) · collection deferred; showing the last good view$/);
    expect(screen.getByText(/^coding is running for alpha/)).toHaveAttribute("title", "Source: context file");
  });

  it("F-034 (retry pass): the untracked-background limit stays visible even when a stage progress text exists (C6)", () => {
    // Ported from .dev/qa/orchestrator-live-activity/retry/evidence/synth-C/qa-c-limit.test.tsx.txt
    const limit = "Idle · last turn complete · a background command is not tracked · implementation returned, not yet picked up.";
    const d = detail({ stage: { ...stage, session_pending_stage: "coding" }, orchestrator: orch({
      state: "idle", activity: limit,
      live: { ...orch().summary.live, state: "idle", line: limit, kind: "none", observed_by: "records" },
      progress: { phase: "returned", text: "coding returned · stage result pending", slug: "alpha",
                  stage: "coding", worker: "codex-a", started_at: null, source_at: null, fresh: true } }) });
    const { container } = banner(d);
    expect(container.textContent).toContain("a background command is not tracked");
  });

  it("control (F-034): the limit is shown as before when there is no stage progress text", () => {
    const limit = "Idle · last turn complete · a background command is not tracked · implementation returned, not yet picked up.";
    const d = detail({ orchestrator: orch({ state: "idle", activity: limit,
      live: { ...orch().summary.live, state: "idle", line: limit, kind: "none", observed_by: "records" } }) });
    const { container } = banner(d);
    expect(container.textContent).toContain("a background command is not tracked");
  });

  it("F2b: the idleDetail limit stays glanceable in the collapsed toggle, not just the expanded panel", () => {
    const limit = "Idle · last turn complete · a background command is not tracked · implementation returned, not yet picked up.";
    const d = detail({ orchestrator: orch({ state: "idle", activity: limit,
      live: { ...orch().summary.live, state: "idle", line: limit, kind: "none", observed_by: "records" } }) });
    const { container } = render(<ActivityBanner detail={d} />);              // collapsed: no `open`
    expect(q(container, ".activity-preview")).toHaveTextContent("a background command is not tracked");
  });

  it("shows the unconfirmed wording and falls back to the activity sentence", () => {
    const d = detail({ orchestrator: orch({ state: "unknown", activity: "Turn started at 10:04 · current activity unconfirmed." }) });
    const { container } = banner(d);
    expect(screen.getByText("Status unconfirmed")).toBeInTheDocument();
    expect(screen.getByText(/Turn started at 10:04 · current activity unconfirmed\./)).toBeInTheDocument();
    expect(q(container, ".activity-needs")).toHaveTextContent("Unconfirmed");
  });

  // cc-initiative-progress-bar: a COMPANION, not an inversion. A plan-less session still shows no
  // bar and no count (C6); the initiative bar is asserted where it lives (InitiativeProgress.test).
  it("always shows Last completed and Needs you; no plan: no bar and no count (C6)", () => {
    const { container } = banner(detail());
    expect(q(container, ".activity-completed")).toHaveTextContent("Last completedNo completed stage recorded");
    expect(q(container, ".activity-needs")).toHaveTextContent("Needs youNo action needed");
    expect(container.querySelector('[role="img"]')).toBeNull();
    expect(container.textContent).not.toMatch(/\d+ of \d+/);
    expect(container.querySelectorAll('[role="progressbar"]')).toHaveLength(0);
  });

  it("is the same banner, with no bar of its own, when the session has an initiative", () => {
    const initiative = { slug: "x", title: "X", kind: "adhoc" as const, end_result: "e",
      steps: [{ id: "t1", title: "T1", state: "current" as const, skip_reason: null, units_done: 0, units_total: 0, task_noun: null },
        { id: "pr", title: "Pull request", state: "todo" as const, skip_reason: null, units_done: 0, units_total: 0, task_noun: null }],
      done: 0, total: 2, skipped: 0, current_step: "t1", condition: "waiting", text: "T1", attention: false,
      closed: false, closed_reason: null, shown_pr: null, prs: [], source_at: null };
    const html = (d: SessionDetailView) => banner(d).container.innerHTML.replace(/_r_[a-z0-9]+_/g, "_id_");
    expect(html(detail({ initiative }))).toBe(html(detail()));
  });

  it("says when the orchestrator view is absent, and still reads the recorded completion", () => {
    const { container } = banner(detail({ orchestrator: null, stage: { ...stage, last_stage_completed: "qa" } }));
    expect(q(container, ".activity-label")).toHaveTextContent(/^Status unconfirmed$/);
    expect(q(container, ".activity-now")).toHaveTextContent("Orchestrator status unavailable for this session.");
    expect(q(container, ".activity-completed")).toHaveTextContent("qa");
    expect(q(container, ".activity-needs")).toHaveTextContent("Unconfirmed");
  });
});

describe("ActivityBanner: current status, completion and owner attention", () => {
  const verified = { ...stage, last_stage_completed: "verify", last_stage_status: "done", last_worker: "claude-sonnet",
    context_updated_at: "2026-09-14T09:00:00Z" };
  const completedProgress = { phase: "completed" as const, text: "verify completed for alpha (context file)", slug: "alpha",
    stage: "verify", worker: "claude-sonnet", started_at: null, source_at: "2026-09-14T09:00:00Z", fresh: false };

  it("acceptance 1: a queued message and a completed verify stage are separate facts", () => {
    const d = detail({ generated_at: "2026-09-14T10:00:00Z", stage: verified, orchestrator: orch({
      state: "queued", activity: "1 message(s) queued for the orchestrator.", queued_count: 1, progress: completedProgress,
      live: { ...orch().summary.live, state: "queued", line: "1 message(s) queued for the orchestrator.", observed_by: "records" } }) });
    const { container } = banner(d);
    expect(q(container, ".activity-banner")).toHaveClass("activity-queued");
    expect(q(container, ".activity-label")).toHaveTextContent(/^Queued$/);
    expect(q(container, ".activity-now")).toHaveTextContent(/^1 message is waiting to be picked up$/);
    expect(q(container, ".activity-now")).not.toHaveTextContent(/completed/);    // never the current activity
    expect(q(container, ".activity-completed")).toHaveTextContent("Last completedverify");
    expect(q(container, ".activity-completed")).toHaveClass("is-complete");
    expect(q(container, ".activity-completed")).not.toHaveTextContent(/ago|09:00/);  // the context file's time dates the file
    expect(q(container, ".activity-needs")).toHaveTextContent("Needs youNo action needed");
  });

  it("counts several queued messages", () => {
    const d = detail({ orchestrator: orch({ state: "queued", queued_count: 3,
      live: { ...orch().summary.live, state: "queued", line: "3 message(s) queued for the orchestrator." } }) });
    const { container } = banner(d);
    expect(q(container, ".activity-now")).toHaveTextContent(/^3 messages are waiting to be picked up$/);
  });

  it("a returned worker result and the last reply are never a completion", () => {
    const d = detail({ orchestrator: orch({ state: "idle",
      progress: { phase: "returned", text: "verify returned · stage result pending", slug: "alpha", stage: "verify",
                  worker: "codex-a", started_at: null, source_at: null, fresh: true },
      latest_update: { text: "I finished verify.", occurred_at: null, age: "1m ago", text_state: "full",
                       predates_open_turn: false, association: "proved", legacy: false } }) });
    const { container } = banner(d);
    expect(q(container, ".activity-completed")).toHaveTextContent("No completed stage recorded");
    expect(q(container, ".activity-completed")).not.toHaveClass("is-complete");
    expect(q(container, ".activity-now")).toHaveTextContent("verify returned · stage result pending");
    expect(container.textContent).not.toContain("I finished verify.");
  });

  it("shows an outcome that qualifies the completion, and reads a completed progress projection", () => {
    const blocked = banner(detail({ stage: { ...verified, last_stage_status: "BLOCKED" } }));
    expect(q(blocked.container, ".activity-completed")).toHaveTextContent("verify · BLOCKED");
    expect(q(blocked.container, ".activity-completed")).not.toHaveClass("is-complete");
    blocked.unmount();
    const projected = banner(detail({ orchestrator: orch({ progress: { ...completedProgress, stage: "review" } }) }));
    expect(q(projected.container, ".activity-completed")).toHaveTextContent("Last completedreview");
  });

  it("acceptance 3: a pane-0 prompt leads Needs you, directs to the terminal, and counts the rest", () => {
    const question: AwaitingOwner = { ...terminal(), kind: "message", pane_label: null, text: "May be waiting.", question: "Which table?" };
    const d = detail({ orchestrator: orch({ state: "waiting_terminal", activity: "Waiting for you in the terminal.",
      live: { ...orch().summary.live, state: "waiting_terminal", line: "Waiting for you in the terminal." },
      awaiting_owner: [question, terminal()] }) });
    const { container } = banner(d);
    expect(q(container, ".activity-banner")).toHaveClass("activity-attention");
    expect(q(container, ".activity-label")).toHaveTextContent(/^Waiting for you in the terminal$/);
    const needs = q(container, ".activity-needs");
    expect(needs).toHaveClass("is-needed");
    expect(needs).toHaveTextContent("Answer in the terminal: Pick?");
    expect(needs).toHaveTextContent("+1 more");
    expect(needs.querySelector(".activity-route")).toBeNull();                   // the line already says where
    expect(q(container, ".activity-detail").querySelector("button")).toBeNull();
  });

  it("a conversational question points to the conversation and a Forge ask to the question tray", () => {
    const question: AwaitingOwner = { ...terminal(), kind: "message", pane_label: null, text: "May be waiting.", question: "Which table?" };
    const first = banner(detail({ orchestrator: orch({ state: "waiting_owner", awaiting_owner: [question] }) }));
    expect(q(first.container, ".activity-needs")).toHaveTextContent("Which table?Reply in the conversation");
    first.unmount();
    const askItem: AwaitingOwner = { ...terminal(), kind: "ask", pane_label: null, question: null, ask_key: ask.object_key, evidence: "record" };
    const second = banner(detail({ asks: [ask], orchestrator: orch({ state: "waiting_owner", awaiting_owner: [askItem] }) }));
    expect(q(second.container, ".activity-needs")).toHaveTextContent("Which option?Answer it in the question tray");
  });

  it("a worker's permission notice is never Needs you", () => {
    const worker = terminal({ pane_label: "pane 2", question: null, options: [], evidence: "board", detail: "" });
    const { container } = banner(detail({ orchestrator: orch({ awaiting_owner: [worker] }) }));
    expect(q(container, ".activity-needs")).toHaveTextContent("Needs youNo action needed");
    expect(container.textContent).not.toContain("pane 2");
  });

  it("working alongside an open owner obligation shows both signals", () => {
    const question: AwaitingOwner = { ...terminal(), kind: "message", pane_label: null, text: "May be waiting.", question: "Which table?" };
    const d = detail({ orchestrator: orch({ state: "working", awaiting_owner: [question],
      live: { ...orch().summary.live, state: "working", line: "Running a command: npm test · also waiting for your reply", kind: "tool", observed_by: "hook" } }) });
    const { container } = banner(d);
    expect(q(container, ".activity-banner")).toHaveClass("activity-working");
    expect(q(container, ".activity-label")).toHaveTextContent(/^Working$/);
    expect(q(container, ".activity-now")).toHaveTextContent("Running a command: npm test · also waiting for your reply");
    expect(q(container, ".activity-needs")).toHaveClass("is-needed");
    expect(q(container, ".activity-needs")).toHaveTextContent("Which table?");
  });

  it("takes freshness from the observation source, with the poll time only as the clock", () => {
    const at = (observed_at: string | null, collection: "ok" | "stale" = "ok") => detail({ generated_at: "2026-09-14T10:04:30Z",
      orchestrator: orch({ state: "waiting_work", live: { ...orch().summary.live, state: "waiting_work", line: "1 background agent running",
        kind: "agent", observed_by: "hook", observed_at } }, { collection }) });
    const fresh = banner(at("2026-09-14T10:04:18Z"));
    expect(q(fresh.container, ".activity-evidence")).toHaveTextContent(/^Observed just now$/);
    fresh.unmount();
    const none = banner(at(null));
    expect(none.container.querySelector(".activity-evidence")).toBeNull();     // no source time, no age
    none.unmount();
    const stale = banner(at("2026-09-14T10:00:30Z", "stale"));
    expect(q(stale.container, ".activity-label")).toHaveTextContent(/^Last known · Waiting on background work$/);
    expect(q(stale.container, ".activity-banner")).toHaveClass("activity-neutral");
    expect(q(stale.container, ".activity-evidence")).toHaveTextContent(
      /^collection deferred; showing the last good view · Last observed 4m ago$/);
    expect(q(stale.container, ".activity-needs")).toHaveTextContent("Needs youNone in the last view");
  });

  it("a retained obligation in a stale view is identified as last known", () => {
    const askItem: AwaitingOwner = { ...terminal(), kind: "ask", pane_label: null, question: null, ask_key: ask.object_key, evidence: "record" };
    const { container } = banner(detail({ asks: [ask], orchestrator: orch({ state: "waiting_owner", awaiting_owner: [askItem] }, { collection: "stale" }) }));
    expect(q(container, ".activity-needs")).toHaveTextContent("Last known: Which option?");
  });

  it("Unconfirmed when the evidence cannot characterize the owner queue; the board's terminal rows when the view is absent", () => {
    const none = banner(detail({ orchestrator: orch({ state: "idle", evidence: "none" }) }));
    expect(q(none.container, ".activity-needs")).toHaveTextContent("Needs youUnconfirmed");
    expect(q(none.container, ".activity-evidence")).toHaveTextContent("no orchestrator turn recorded yet");
    none.unmount();
    const row: BoardItem = { condition: "NEEDS-PERMISSION", row_class: "hot", state: "needs-input", msg: "allow Bash(rm)?",
      slug: null, stage: null, acked: false, session: "forge-x", root: "/p/a", label: "a" };
    const board = banner(detail({ orchestrator: null, board_items: [row] }));
    expect(q(board.container, ".activity-needs")).toHaveTextContent("Answer in the terminal: allow Bash(rm)?");
  });

  it("long unbroken status, stage and reason text stays in the banner as wrapping text", () => {
    const long = "x".repeat(300);
    const d = detail({ stage: { ...stage, session_pending_stage: long }, orchestrator: orch({ state: "working",
      live: { ...orch().summary.live, state: "working", line: `Running a command: ${long}`, kind: "tool", observed_by: "hook" } }) });
    const { container } = banner(d);
    expect(q(container, ".activity-pending")).toHaveTextContent(long);
    expect(q(container, ".activity-now")).toHaveTextContent(long);
  });

  it("discloses evidence on request while the same live region stays mounted", () => {
    const onOpenChange = vi.fn();
    const d = detail({ stage: verified, orchestrator: orch({ state: "queued", queued_count: 1 }) });
    const ui = render(<ActivityBanner detail={d} onOpenChange={onOpenChange} />);
    const status = screen.getByRole("status");
    const toggle = screen.getByRole("button", { name: /^Orchestrator activity · Queued/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("Last · verify")).toBeVisible();
    expect(screen.getByText("1 message is waiting to be picked up")).not.toBeVisible();
    fireEvent.click(toggle);
    expect(onOpenChange).toHaveBeenCalledWith(true);
    ui.rerender(<ActivityBanner detail={d} open onOpenChange={onOpenChange} />);
    const panel = screen.getByRole("region", { name: "Orchestrator activity" });
    expect(toggle).toHaveAttribute("aria-controls", panel.id);
    expect(panel).toHaveTextContent("1 message is waiting to be picked up");
    expect(screen.getByRole("status")).toBe(status);
  });

  it("announces only the state and the owner obligation, so age-only polls stay quiet", () => {
    const view = (generated_at: string, line: string, awaiting_owner: AwaitingOwner[] = []) => detail({ generated_at,
      orchestrator: orch({ state: "working", awaiting_owner, live: { ...orch().summary.live, state: "working", line, kind: "tool",
        observed_by: "hook", since: "2026-09-14T10:00:00Z", observed_at: "2026-09-14T10:00:00Z" } }) });
    const ui = render(<ActivityBanner detail={view("2026-09-14T10:00:10Z", "Running a command: a")} />);
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Orchestrator Working. Needs you: No action needed.");
    ui.rerender(<ActivityBanner detail={view("2026-09-14T10:09:10Z", "Running a command: b")} />);
    expect(q(ui.container, ".activity-preview")).toHaveTextContent("Running a command: b · 9m");
    expect(status).toHaveTextContent("Orchestrator Working. Needs you: No action needed.");   // unchanged
    const question: AwaitingOwner = { ...terminal(), kind: "message", pane_label: null, text: "May be waiting.", question: "Which table?" };
    ui.rerender(<ActivityBanner detail={view("2026-09-14T10:09:12Z", "Running a command: b", [question])} />);
    expect(status).toHaveTextContent(/^Orchestrator Working\. Needs you: Which table\?$/);
  });

  it.each([
    ["queued", "activity-queued", "Queued"], ["working", "activity-working", "Working"],
    ["waiting_work", "activity-working", "Waiting on background work"], ["waiting_owner", "activity-attention", "Waiting for you"],
    ["waiting_terminal", "activity-attention", "Waiting for you in the terminal"], ["idle", "activity-neutral", "Idle"],
    ["unknown", "activity-neutral", "Status unconfirmed"],
  ] as const)("state %s uses the %s tone and its plain-language label", (state, tone, label) => {
    const { container } = banner(detail({ orchestrator: orch({ state, live: { ...orch().summary.live, state } }) }));
    expect(q(container, ".activity-banner")).toHaveClass(tone);
    expect(q(container, ".activity-label")).toHaveTextContent(new RegExp(`^${label}$`));
    expect(q(container, ".activity-orb svg")).toHaveAttribute("aria-hidden", "true");
  });
});


describe("OpenItems", () => {
  it("renders a pane-0 dialog with its question and options and NO button", () => {
    openItems(detail({ orchestrator: orch({ state: "waiting_terminal", awaiting_owner: [terminal()] }) }));
    expect(screen.getByText("Answer in the terminal · pane 0")).toBeInTheDocument();
    expect(screen.getByText("A")).toBeInTheDocument();
    expect(screen.getByText("Question 1 of 2")).toBeInTheDocument();
    expect(screen.getByText(/not a Forge ask/)).toBeInTheDocument();
    expect(screen.getByText(/cannot be answered from the browser/)).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("never claims the browser cannot approve it once buttons are shown (finding 3)", () => {
    const item = terminal({ question_count: 1, answerable: true, dialog_id: "o-1" });
    openItems(detail({ orchestrator: orch({ state: "waiting_terminal", awaiting_owner: [item] }) }),
      { onAnswer: vi.fn(), busy: false });
    expect(screen.queryByText(/cannot be answered from the browser/)).toBeNull();
    expect(screen.queryByText(/the browser cannot approve it/)).toBeNull();
  });

  it("renders an answer button per option only when the dialog is answerable, and posts the chosen index", () => {
    const onAnswer = vi.fn();
    const item = terminal({ question_count: 1, answerable: true, dialog_id: "o-" + "1".repeat(32) });
    openItems(detail({ orchestrator: orch({ state: "waiting_terminal", awaiting_owner: [item] }) }),
      { onAnswer, busy: false });
    const buttons = screen.getAllByRole("button");
    expect(buttons.map((b) => b.textContent)).toEqual(["A", "B"]);
    fireEvent.click(screen.getByRole("button", { name: "B" }));
    expect(onAnswer).toHaveBeenCalledWith("answer-terminal", { dialog_id: item.dialog_id, option_index: 2 });
  });

  it("disables the answer buttons while a request is in flight for this session", () => {
    const item = terminal({ question_count: 1, answerable: true, dialog_id: "o-1" });
    openItems(detail({ orchestrator: orch({ awaiting_owner: [item] }) }), { onAnswer: vi.fn(), busy: true });
    for (const button of screen.getAllByRole("button")) expect(button).toBeDisabled();
  });

  it("disables the answer buttons when mutations are off (finding 6)", () => {
    const onAnswer = vi.fn();
    const item = terminal({ question_count: 1, answerable: true, dialog_id: "o-1" });
    openItems(detail({ orchestrator: orch({ awaiting_owner: [item] }) }),
      { onAnswer, busy: false, mutationsEnabled: false });
    for (const button of screen.getAllByRole("button")) expect(button).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "A" }));
    expect(onAnswer).not.toHaveBeenCalled();
  });

  it("shows a sent confirmation after delivery and keeps the buttons disabled", () => {
    const onAnswer = vi.fn();
    const item = terminal({ question_count: 1, answerable: true, dialog_id: "o-1" });
    const d = detail({ orchestrator: orch({ awaiting_owner: [item] }) });
    const view = render(<OpenItems detail={d} matched={new Set()} onAnswer={onAnswer} busy={false} />);
    fireEvent.click(screen.getByRole("button", { name: "B" }));
    view.rerender(<OpenItems detail={d} matched={new Set()} onAnswer={onAnswer} busy={false}
      outcome={{ action: "answer-terminal", receipt: receipt("answer-terminal") }} />);
    expect(screen.getByText("Sent option 2 — waiting for the terminal to confirm.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "B" })).toBeDisabled();
  });

  it("re-enables the buttons if the terminal has not confirmed within the timeout (2b)", () => {
    vi.useFakeTimers();
    try {
      const onAnswer = vi.fn();
      const item = terminal({ question_count: 1, answerable: true, dialog_id: "o-1" });
      const d = detail({ orchestrator: orch({ awaiting_owner: [item] }) });
      const view = render(<OpenItems detail={d} matched={new Set()} onAnswer={onAnswer} busy={false} />);
      fireEvent.click(screen.getByRole("button", { name: "B" }));
      view.rerender(<OpenItems detail={d} matched={new Set()} onAnswer={onAnswer} busy={false}
        outcome={{ action: "answer-terminal", receipt: receipt("answer-terminal") }} />);
      expect(screen.getByRole("button", { name: "B" })).toBeDisabled();
      act(() => { vi.advanceTimersByTime(5000); });
      expect(screen.getByRole("button", { name: "B" })).not.toBeDisabled();
      expect(screen.queryByText(/waiting for the terminal to confirm/)).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows the server's refusal reason and re-enables the buttons", () => {
    const onAnswer = vi.fn();
    const item = terminal({ question_count: 1, answerable: true, dialog_id: "o-1" });
    const d = detail({ orchestrator: orch({ awaiting_owner: [item] }) });
    const view = render(<OpenItems detail={d} matched={new Set()} onAnswer={onAnswer} busy={false} />);
    fireEvent.click(screen.getByRole("button", { name: "A" }));
    view.rerender(<OpenItems detail={d} matched={new Set()} onAnswer={onAnswer} busy={false}
      outcome={{ action: "answer-terminal", error: "object_changed: the dialog changed between display and launch" }} />);
    expect(screen.getByRole("alert")).toHaveTextContent("object_changed");
    expect(screen.getByRole("button", { name: "A" })).not.toBeDisabled();
  });

  it("names a worker notice by pane and never as the orchestrator waiting", () => {
    openItems(detail({ orchestrator: orch({ awaiting_owner: [terminal({ pane_label: "pane 2", question: null, options: [], evidence: "board", detail: "" })] }) }));
    expect(screen.getByText("A worker (pane 2) is waiting for terminal permission.")).toBeInTheDocument();
    expect(screen.queryByText(/Answer in the terminal/)).toBeNull();
  });

  it("falls back to terminal-required board rows when the orchestrator view is absent", () => {
    const row: BoardItem = { condition: "NEEDS-PERMISSION", row_class: "hot", state: "needs-input", msg: "allow Bash(rm)?",
      slug: null, stage: null, acked: false, session: "forge-x", root: "/p/a", label: "a" };
    openItems(detail({ orchestrator: null, board_items: [row] }));
    expect(screen.getByText("Answer in the terminal")).toBeInTheDocument();
    expect(screen.getByText(/not a Forge ask/)).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("shows an unmatched conversational question as a trailing block", () => {
    openItems(detail({ orchestrator: orch({ awaiting_owner: [{ ...terminal(), kind: "message", pane_label: null,
      text: "May be waiting for your reply.", question: "Which table?" }] }) }));
    expect(screen.getByText("Orchestrator is asking")).toBeInTheDocument();
    expect(screen.getByText("Which table?")).toBeInTheDocument();
  });

  it("moves a Forge ask out of OpenItems into the collapsed QuestionTray", () => {
    const d = detail({ asks: [ask] });
    const open = openItems(d);
    expect(screen.queryByText("Question")).toBeNull();
    open.unmount();
    const { container } = render(<QuestionTray detail={d} onAnswer={vi.fn()} onDismiss={vi.fn()}
      busy={false} mutationsEnabled />);
    expect(screen.getByText("Question")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Answer" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Dismiss" })).toBeInTheDocument();
    expect(container.querySelector("details")!.hasAttribute("open")).toBe(false);
    expect(screen.queryByRole("textbox")).toBeNull();
  });
});

describe("TranscriptPanel", () => {
  it("fetches once per revision, never on a bare re-render, and labels speakers and delivery", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([
      msg("a", "owner", "please do X", { delivery: "accepted", origin: "dispatch" }),
      msg("b", "orchestrator", "done X"),
      msg("c", "sender", "relay note", { sender_label: "codex-a", delivery: "queued", origin: "dispatch" })]));
    wrap(<TranscriptPanel detail={detail()} />);
    expect(await screen.findByText("please do X")).toBeInTheDocument();
    expect(screen.getByText("You")).toBeInTheDocument();
    expect(screen.getByText("Orchestrator")).toBeInTheDocument();
    expect(screen.getByText("codex-a")).toBeInTheDocument();
    expect(screen.getByText(/received by the orchestrator/)).toBeInTheDocument();
    expect(screen.getByText(/queued · not yet received/)).toBeInTheDocument();
    expect(api.getTranscript).toHaveBeenCalledTimes(1);
    expect(api.getTranscript).toHaveBeenCalledWith("s-1");
  });

  it("shows a thinking row after the last message while the orchestrator thinks, and swaps it for a working row once a tool starts (V1)", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([msg("a", "owner", "please do X", { delivery: "accepted" })]));
    const live = { ...orch().summary.live, state: "working" as const, line: "Thinking or writing",
      kind: "model" as const, observed_by: "hook" as const, since: "2026-09-14T10:00:00Z" };
    const thinking = detail({ generated_at: "2026-09-14T10:00:07Z",
      orchestrator: orch({ state: "working", activity: "Thinking or writing", live }) });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const ui = render(<QueryClientProvider client={client}><TranscriptPanel detail={thinking} now="2026-09-14T10:00:08Z" /></QueryClientProvider>);
    await screen.findByText("please do X");
    const row = ui.container.querySelector(".thinking-row") as HTMLElement;
    expect(row).toHaveTextContent("OrchestratorThinking · 8s");
    expect(row.querySelector(".thinking-dots")).toHaveAttribute("aria-hidden", "true");
    // the row follows the transcript list, so it sits under the owner's message
    expect(ui.container.querySelector(".transcript-list")!.compareDocumentPosition(row) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(ui.container.querySelector(".working-row")).toBeNull();
    // V1: a verified tool call (kind "tool", still hook-observed) replaces Thinking with an
    // in-thread Working row carrying the live activity text, mirroring the mockup's Working view.
    const working = detail({ generated_at: "2026-09-14T10:00:09Z", orchestrator: orch({ state: "working",
      activity: "Running a command: npm test", live: { ...live, kind: "tool", line: "Running a command: npm test" } }) });
    ui.rerender(<QueryClientProvider client={client}><TranscriptPanel detail={working} /></QueryClientProvider>);
    expect(ui.container.querySelector(".thinking-row")).toBeNull();
    const workingRow = ui.container.querySelector(".working-row") as HTMLElement;
    // V1 mirrors the mockup's full-width Working bubble: no "Orchestrator" speaker column (F8).
    expect(workingRow).toHaveTextContent("WorkingRunning a command: npm test");
    expect(workingRow.querySelector(".message-head")).toBeNull();
    expect(workingRow.querySelector(".working-dots")).toHaveAttribute("aria-hidden", "true");
    // the turn ends: the row is gone, same as Thinking's own transience
    const idle = detail({ orchestrator: orch({ state: "idle", activity: "Idle · last turn complete." }) });
    ui.rerender(<QueryClientProvider client={client}><TranscriptPanel detail={idle} /></QueryClientProvider>);
    expect(ui.container.querySelector(".working-row")).toBeNull();
  });

  it("refetches only when transcript_revision changes", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([msg("a", "owner", "one")]));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const ui = render(<QueryClientProvider client={client}><TranscriptPanel detail={detail()} /></QueryClientProvider>);
    await screen.findByText("one");
    ui.rerender(<QueryClientProvider client={client}><TranscriptPanel detail={detail({ revision: 2 })} /></QueryClientProvider>);
    expect(api.getTranscript).toHaveBeenCalledTimes(1);
    ui.rerender(<QueryClientProvider client={client}><TranscriptPanel detail={detail({ orchestrator: orch({}, { transcript_revision: "r2" }) })} /></QueryClientProvider>);
    await waitFor(() => expect(api.getTranscript).toHaveBeenCalledTimes(2));
  });

  it("labels incomplete coverage as Retained transcript with the exact note", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([], { coverage: "retained",
      coverage_note: "Retained transcript: 1 malformed turn record(s) skipped." }));
    wrap(<TranscriptPanel detail={detail({ orchestrator: orch({}, { transcript_coverage: "retained" }) })} />);
    expect(await screen.findByText("Retained transcript")).toBeInTheDocument();
    expect(await screen.findByText(/1 malformed turn record/)).toBeInTheDocument();
  });

  it("marks truncated, snippet, unavailable and unresolved messages", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([
      msg("a", "orchestrator", "x", { text_state: "truncated" }), msg("b", "owner", "y", { text_state: "snippet" }),
      msg("c", "orchestrator", "", { text_state: "unavailable" }), msg("d", "orchestrator", "z", { association: "unresolved" })]));
    wrap(<TranscriptPanel detail={detail()} />);
    expect(await screen.findByText(/Clipped to 64 KiB/)).toBeInTheDocument();
    expect(screen.getByText(/Only a short snippet/)).toBeInTheDocument();
    expect(screen.getByText(/Message text unavailable/)).toBeInTheDocument();
    const note = "Could not be paired with a specific message; shown where it was recorded.";
    const info = screen.getByRole("button", { name: note });
    expect(info).toHaveAttribute("title", note);
    expect(info).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText(note)).not.toBeVisible();
    info.focus();
    expect(info).toHaveFocus();
    fireEvent.click(info);
    expect(info).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText(note)).toBeVisible();
  });

  it("loads earlier pages, keeps order, and resets on cursor_invalid", async () => {
    vi.mocked(api.getTranscript).mockImplementation(async (_k, cursor) => cursor === "o-older"
      ? pageOf([msg("001", "owner", "oldest")])
      : pageOf([msg("005", "owner", "newest")], { has_older: true, older_cursor: "o-older" }));
    wrap(<TranscriptPanel detail={detail()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Show earlier messages" }));
    expect(await screen.findByText("oldest")).toBeInTheDocument();
    const items = screen.getAllByRole("listitem").map((li) => li.textContent);
    expect(items[0]).toContain("oldest");
    expect(items[1]).toContain("newest");
    vi.mocked(api.getTranscript).mockImplementation(async (_k, cursor) => {
      if (cursor) throw new api.ApiProblem(409, { code: "cursor_invalid", detail: "x", revision: null, current_object_key: null });
      return pageOf([msg("005", "owner", "newest")], { has_older: true, older_cursor: "o-older" });
    });
    wrap(<TranscriptPanel detail={detail({ identity: { ...detail().identity, key: "s-2" } })} />);
    const buttons = await screen.findAllByRole("button", { name: "Show earlier messages" });
    fireEvent.click(buttons[buttons.length - 1]!);
    expect(await screen.findByText(/reloaded from the newest page/)).toBeInTheDocument();
  });

  it("marks the message that asked a conversational question in place, with no extra block", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([msg("a", "orchestrator", "QA found duplicates.\n\nFix the key, or scope per tenant?")]));
    const question: AwaitingOwner = { ...terminal(), kind: "message", pane_label: null, text: "May be waiting.", question: "Fix the key, or scope per tenant?" };
    wrap(<TranscriptPanel detail={detail({ orchestrator: orch({ awaiting_owner: [question] }) })} />);
    expect(await screen.findByText(/QA found duplicates/)).toBeInTheDocument();
    expect(screen.getAllByText("Orchestrator is asking")).toHaveLength(1);
    expect(screen.getByRole("listitem")).toHaveClass("asking");
  });

  it("renders an unpaired orchestrator reply as an ordinary message and no notification text", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([msg("b", "orchestrator", "Harness turn reply.", { association: "proved" })]));
    wrap(<TranscriptPanel detail={detail()} />);
    const item = (await screen.findByText("Harness turn reply.")).closest("li")!;
    expect(item).toHaveClass("message-orchestrator");
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    expect(screen.queryByText(/notification/i)).toBeNull();
  });
});

describe("Live activity and interim messages", () => {
  it("renders the one live line for working, waiting_work and reasoned unknown", () => {
    const cases = [
      ["working", "Running a command: pytest -q", null],
      ["waiting_work", "Waiting on codex-a for coding", null],
      ["unknown", "The orchestrator pane is gone", "pane_gone"],
    ] as const;
    for (const [state, line, unknown_reason] of cases) {
      const view = orch({ state, live: { ...orch().summary.live, state, line,
        since: "2026-09-14T10:00:00Z", kind: state === "waiting_work" ? "worker_stage" : "tool",
        unknown_reason } });
      const ui = render(<ActivityBanner detail={detail({ orchestrator: view, generated_at: "2026-09-14T10:00:40Z" })} />);
      expect(q(ui.container, ".activity-now")).toHaveTextContent(`${line} · 40s`);
      ui.unmount();
    }
  });

  const stamp = (minute: number) => `2026-09-14T10:${String(minute).padStart(2, "0")}:00Z`;
  const step = (n: number, over: Partial<TranscriptMessage> = {}) => msg(
    `step-${String(n).padStart(2, "0")}`, "orchestrator", `Update ${n}\n\nFull body for update ${n}`,
    { kind: "interim", occurred_at: stamp(n - 1), ...over },
  );

  it.each([1, 3, 11])("groups %i consecutive steps above the reply", async (count) => {
    const steps = Array.from({ length: count }, (_, n) => step(n + 1));
    const reply = msg("z", "orchestrator", "Final result", { occurred_at: stamp(14) });
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([...steps.reverse(), reply]));
    const { container } = wrap(<TranscriptPanel detail={detail({ generated_at: stamp(15) })} />);
    const label = `Worked for 14 min · ${count} ${count === 1 ? "step" : "steps"}`;
    const disclosure = await screen.findByRole("button", { name: label });
    const [log, answer] = container.querySelectorAll(".transcript-list > li");
    expect(container.querySelectorAll(".transcript-list > li")).toHaveLength(2);
    expect(log).toHaveAttribute("data-thread-anchor");
    expect(answer).toHaveTextContent("Final result");
    expect(disclosure).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Full body for update 1")).toBeNull();
    fireEvent.click(disclosure);
    expect(disclosure).toHaveAttribute("aria-expanded", "true");
    const timeline = document.getElementById(disclosure.getAttribute("aria-controls")!)!;
    expect(within(timeline).getAllByRole("listitem")).toHaveLength(count);
    expect(within(timeline).getAllByRole("listitem")[0]).toHaveTextContent("Full body for update 1");
    expect(within(timeline).getAllByRole("listitem")[count - 1]).toHaveTextContent(`Full body for update ${count}`);
    expect(timeline.querySelector("time")).toHaveAttribute("title", stamp(0));
    fireEvent.click(disclosure);
    expect(disclosure).toHaveAttribute("aria-expanded", "false");
    expect(timeline).not.toBeVisible();
  });

  it("keeps owner and sender rows in order and groups only orchestrator interims", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([
      step(1),
      msg("owner", "owner", "Owner interruption", { sort_key: "step-01a", delivery: "accepted" }),
      step(2),
      msg("sender", "sender", "Sender interim", { sort_key: "step-02a", kind: "interim" }),
    ]));
    const { container } = wrap(<TranscriptPanel detail={detail()} />);
    await screen.findByText("Owner interruption");
    const rows = Array.from(container.querySelectorAll(".transcript-list > li"));
    expect(rows.map((row) => row.classList[0])).toEqual(["work-log", "message", "work-log", "message"]);
    expect(rows[3]!.querySelector("details.interim summary")).toHaveTextContent("Sender interim");
    fireEvent.click(within(rows[0] as HTMLElement).getByRole("button"));
    expect(within(rows[2] as HTMLElement).getByRole("button")).toHaveAttribute("aria-expanded", "false");
  });

  it("keeps a matched question on its grouped row while the log is collapsed", async () => {
    const question: AwaitingOwner = { ...terminal(), kind: "message", question: "Which branch should I use?" };
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([
      step(1, { text: "Preparing the follow-up. Which branch should I use?" }),
    ]));
    const { container } = wrap(<TranscriptPanel detail={detail({ orchestrator: orch({ awaiting_owner: [question] }) })} />);
    const disclosure = await screen.findByRole("button", { name: "Worked for 0s · 1 step" });
    expect(disclosure).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("Orchestrator is asking").closest(".work-log")).toHaveClass("asking");
    expect(container.querySelector(".open-item.asking")).toBeNull();
  });

  it("keeps a known finished tail collapsed during a later hook-observed turn", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([step(1)]));
    const active = orch({
      state: "working", live: { ...orch().summary.live, kind: "model", observed_by: "hook" },
    });
    const { container } = wrap(<TranscriptPanel detail={detail({ orchestrator: active })} />);
    expect(await screen.findByRole("button", { name: "Worked for 0s · 1 step" })).toBeVisible();
    expect(container.querySelector(".thinking-row")).toBeVisible();
    expect(screen.queryByText("Orchestrator is working")).toBeNull();
  });

  it("does not use a different turn's adjacent reply as the duration endpoint", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([
      step(1, { turn_id: "first-turn" }),
      step(2, { turn_id: "first-turn" }),
      msg("z", "orchestrator", "Different turn", { turn_id: "second-turn", occurred_at: stamp(14) }),
    ]));
    wrap(<TranscriptPanel detail={detail()} />);
    expect(await screen.findByRole("button", { name: "Worked for 1 min · 2 steps" })).toBeVisible();
  });

  it.each(["idle", "unknown"] as const)("closes a cached working tail on newer records-backed %s without refetching", async (state) => {
    const original = step(1, { turn_state: "working" });
    vi.mocked(api.getTranscript).mockResolvedValueOnce(pageOf([original]));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const panel = (view: OrchestratorView) => (
      <QueryClientProvider client={client}>
        <TranscriptPanel detail={detail({ orchestrator: view })} now={stamp(10)} />
      </QueryClientProvider>
    );
    const idle = orch();
    const ui = render(panel(idle));
    expect(await screen.findByText("Orchestrator is working")).toBeVisible();
    ui.rerender(panel(orch({ state, evidence: state === "idle" ? "exact" : "none",
      live: { ...idle.summary.live, state, observed_at: stamp(5) } })));
    expect(screen.getByRole("button", { name: "Worked for 0s · 1 step" })).toBeVisible();
    expect(api.getTranscript).toHaveBeenCalledTimes(1);

    const active = { state: "working" as const, live: { ...idle.summary.live, state: "working" as const,
      kind: "model" as const, observed_by: "hook" as const } };
    ui.rerender(panel(orch(active)));
    expect(screen.queryByText("Orchestrator is working")).toBeNull();
    vi.mocked(api.getTranscript).mockResolvedValueOnce(pageOf([original, step(2, { turn_state: "working" })]));
    ui.rerender(panel(orch(active, { transcript_revision: "r2" })));
    expect(await screen.findByText("Orchestrator is working")).toBeVisible();
  });

  it("merges an earlier page across the work-log boundary", async () => {
    vi.mocked(api.getTranscript).mockImplementation(async (_key, cursor) => cursor
      ? pageOf([step(1), step(2)])
      : pageOf([step(2), step(3)], { has_older: true, older_cursor: "earlier" }));
    const { container } = wrap(<TranscriptPanel detail={detail()} />);
    await screen.findByRole("button", { name: "Worked for 1 min · 2 steps" });
    fireEvent.click(screen.getByRole("button", { name: "Show earlier messages" }));
    fireEvent.click(await screen.findByRole("button", { name: "Worked for 2 min · 3 steps" }));
    expect(container.querySelectorAll(".transcript-list > .work-log")).toHaveLength(1);
    expect(screen.getAllByText("Update 2")).toHaveLength(1);
  });

  it.each(["working step", "thinking", "working row"])("uses %s evidence for a live tail and shows the last three full updates", async (evidence) => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf(Array.from({ length: 11 }, (_, n) =>
      step(n + 1, { turn_state: evidence === "working step" ? "working" : null }))));
    const live = evidence === "working step" ? orch() : orch({
      state: "working",
      live: { ...orch().summary.live, state: "working", kind: evidence === "thinking" ? "model" : "tool", observed_by: "hook" },
    });
    const { container } = wrap(<TranscriptPanel detail={detail({ orchestrator: live, generated_at: stamp(10) })} now={stamp(14)} />);
    const heading = await screen.findByText("Orchestrator is working");
    expect(heading.parentElement).toHaveTextContent("Orchestrator is working · 14 min · 11 steps");
    expect(container.querySelector(".working-row, .thinking-row")).toBeNull();
    const preview = container.querySelector<HTMLElement>(".work-log-preview")!;
    expect(within(preview).getAllByRole("listitem")).toHaveLength(3);
    expect(screen.queryByText("Update 8")).toBeNull();
    expect(screen.getByText("Full body for update 11")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Show all 11 steps" }));
    expect(screen.getByRole("button", { name: "Show latest steps" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Full body for update 1")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Show latest steps" }));
    expect(screen.queryByText("Update 1")).toBeNull();
  });

  it.each([
    [{ occurred_at: null }, {}],
    [{ time_uncertain: true }, {}],
    [{}, { time_uncertain: true }],
    [{}, { occurred_at: "invalid" }],
    [{}, { occurred_at: "2026-09-13T10:00:00Z" }],
  ])("omits duration for unavailable, uncertain or reversed times (%o, %o)", async (first, final) => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([
      step(1, first), msg("z", "orchestrator", "Final result", { occurred_at: stamp(14), ...final }),
    ]));
    wrap(<TranscriptPanel detail={detail({ generated_at: stamp(16) })} />);
    expect(await screen.findByRole("button", { name: "1 step" })).toBeVisible();
    expect(screen.queryByText(/Worked for/)).toBeNull();
  });

  it("uses local clock dates and retains owner metadata and approximate timestamps", async () => {
    const local = new Date(2026, 8, 13, 9, 42);
    const at = local.toISOString();
    const now = new Date(2026, 8, 14, 9, 56).toISOString();
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([
      msg("a", "owner", "Owner text", { occurred_at: at, time_uncertain: true,
        delivery: "accepted", identity: "limited", turn_state: "incomplete" }),
      msg("b", "orchestrator", "Reply", { occurred_at: now }),
    ]));
    wrap(<TranscriptPanel detail={detail({ generated_at: now })} />);
    const clock = await screen.findByTitle(at);
    expect(clock).toHaveTextContent(`9:42 · ${local.toLocaleDateString(undefined, { month: "short", day: "numeric" })} (approximate)`);
    expect(clock.parentElement).toHaveTextContent("received by the orchestrator · limited identity evidence · turn did not complete cleanly");
    expect(screen.getByTitle(now)).toHaveTextContent(/^9:56$/);
  });

  it("retains an open log on polls and same-ID replacement, then collapses when the reply arrives", async () => {
    const steps = Array.from({ length: 4 }, (_, n) => step(n + 1, { turn_state: "working" }));
    vi.mocked(api.getTranscript).mockResolvedValueOnce(pageOf(steps));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const ui = render(<QueryClientProvider client={client}><TranscriptPanel detail={detail()} now={stamp(11)} /></QueryClientProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "Show all 4 steps" }));
    const rerender = (revision: string) => ui.rerender(<QueryClientProvider client={client}>
      <TranscriptPanel detail={detail({ orchestrator: orch({}, { transcript_revision: revision }) })} now={stamp(12)} />
    </QueryClientProvider>);
    rerender("r1");
    expect(screen.getByRole("button", { name: "Show latest steps" })).toHaveAttribute("aria-expanded", "true");
    vi.mocked(api.getTranscript).mockResolvedValueOnce(pageOf([{ ...steps[0]!, text: "Persisted body" }, ...steps.slice(1)], { transcript_revision: "r2" }));
    rerender("r2");
    expect(await screen.findByText("Persisted body")).toBeVisible();
    expect(screen.getByRole("button", { name: "Show latest steps" })).toHaveAttribute("aria-expanded", "true");
    vi.mocked(api.getTranscript).mockResolvedValueOnce(pageOf([...steps,
      msg("z", "orchestrator", "Final reply", { occurred_at: stamp(14) })], { transcript_revision: "r3" }));
    rerender("r3");
    const collapsed = await screen.findByRole("button", { name: "Worked for 14 min · 4 steps" });
    expect(collapsed).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(collapsed);
    rerender("r3");
    expect(collapsed).toHaveAttribute("aria-expanded", "true");
  });

  it("shows exactly one as-of line during an open turn and none after completion", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([]));
    const live = { ...orch().summary.live, conversation: "as_of" as const,
      conversation_note: "Turn in progress", text_as_of: "2026-09-14T10:02:31Z" };
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const ui = render(<QueryClientProvider client={client}><TranscriptPanel detail={detail({ orchestrator: orch({ live }) })} /></QueryClientProvider>);
    expect(await screen.findAllByText(/Turn in progress · messages shown as of/)).toHaveLength(1);
    ui.rerender(<QueryClientProvider client={client}><TranscriptPanel detail={detail({ orchestrator: orch() })} /></QueryClientProvider>);
    expect(screen.queryByText(/messages shown as of/)).toBeNull();
  });

  it("does not add conversation rows when only activity changes", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([msg("f", "orchestrator", "Final")]));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const ui = render(<QueryClientProvider client={client}><TranscriptPanel detail={detail()} /></QueryClientProvider>);
    expect(await screen.findAllByRole("listitem")).toHaveLength(1);
    ui.rerender(<QueryClientProvider client={client}><TranscriptPanel detail={detail({ orchestrator: orch({ state: "working",
      live: { ...orch().summary.live, state: "working", line: "Running an agent", kind: "agent" } }) })} /></QueryClientProvider>);
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
  });
});

describe("SessionDetail layout", () => {
  const base = { mutationsEnabled: true, draft: "", draftTick: 0, onDraftChange: vi.fn(), onAction: vi.fn(),
                 busy: false, receipt: null, problem: null };

  it("has no tabs, shows the conversation, keeps Details closed, and has Pause but not Stop in the header", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([]));
    wrap(<SessionDetail {...base} detail={detail()} />);
    expect(screen.queryByRole("tab")).toBeNull();
    await waitFor(() => expect(api.getTranscript).toHaveBeenCalledTimes(1));
    expect(screen.getByLabelText("message")).toBeInTheDocument();
    expect(screen.queryByText("Stage facts")).toBeNull();
    expect(screen.getByRole("button", { name: "Pause pipeline" })).toHaveAttribute("title",
      "Asks the orchestrator to pause after the current stage. The session stays open.");
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();               // on the selected inbox row instead
    fireEvent.click(screen.getByRole("button", { name: "Session actions" }));
    expect(screen.getByRole("button", { name: "Clear context" })).toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole("button", { name: "Clear context" }), { key: "Escape" });
    const toggle = screen.getByRole("button", { name: "Details" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(screen.getByRole("heading", { name: "Stage facts" })).toBeInTheDocument();
    expect(screen.getByText("Source excerpt")).toBeInTheDocument();
    expect(screen.getByLabelText("message")).toBeInTheDocument();          // the composer stays
  });

  it("sends Pause from the header and shows its outcome above the composer without opening Details", () => {
    const onAction = vi.fn();
    const ui = wrap(<SessionDetail {...base} onAction={onAction} detail={detail()} />);
    fireEvent.click(screen.getByRole("button", { name: "Pause pipeline" }));
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(onAction).toHaveBeenCalledWith("pause", { control: "pause" });
    ui.unmount();
    const { container } = wrap(<SessionDetail {...base} detail={detail()} outcome={{ action: "pause", requestId: "p1", receipt: receipt("pause", "p1") }} />);
    expect(container.querySelector(".composer-dock")?.textContent).toContain("pause outcome");
    expect(screen.getByRole("button", { name: "Details" })).toHaveAttribute("aria-expanded", "false");
  });

  it("falls back to the project name under the session name when there is no pipeline", () => {
    const none = detail({ stage: { ...stage, active_pipeline: null } });
    const ui = wrap(<SessionDetail {...base} detail={none} projectName="forge-toolkit" />);
    expect(screen.getByText("forge-toolkit")).toHaveClass("session-pipeline");
    ui.unmount();
    wrap(<SessionDetail {...base} detail={detail({ stage: { ...stage, active_pipeline: "command-center-project-sessions" } })} projectName="forge-toolkit" />);
    expect(screen.getByText("command-center-project-sessions")).toHaveClass("session-pipeline");
    expect(screen.queryByText("forge-toolkit")).toBeNull();
  });

  it("offers Save as project only when the app passes it (D6), and names a test session's parent (D3)", () => {
    const onSave = vi.fn();
    const ui = wrap(<SessionDetail {...base} detail={detail()} onSaveAsProject={onSave} />);
    fireEvent.click(screen.getByRole("button", { name: "Save as project" }));
    expect(onSave).toHaveBeenCalledTimes(1);
    ui.unmount();
    const test = detail();
    wrap(<SessionDetail {...base} detail={{ ...test, identity: { ...test.identity, ephemeral: true, parent_session: "forgetoolkit" } }} />);
    expect(screen.queryByRole("button", { name: "Save as project" })).toBeNull();
    expect(screen.getByText("Test session started by forgetoolkit")).toBeInTheDocument();
  });

  it("opens Details ONCE per park/resolve/ack outcome and shows it there", () => {
    const outcome = { action: "ack", requestId: "req-9", receipt: receipt("ack", "req-9") };
    const ui = wrap(<SessionDetail {...base} detail={detail()} outcome={outcome} />);
    expect(screen.getByRole("button", { name: "Thread" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("region", { name: "Details" })).toHaveTextContent("ack outcome");
    fireEvent.click(screen.getByRole("button", { name: "Thread" }));
    ui.rerender(<QueryClientProvider client={new QueryClient()}><SessionDetail {...base} detail={{ ...detail(), revision: 2 }} outcome={outcome} /></QueryClientProvider>);
    expect(screen.getByRole("button", { name: "Details" })).toHaveAttribute("aria-expanded", "false");
    ui.unmount();                                   // a session switch or reload remounts the pane
    wrap(<SessionDetail {...base} detail={detail()} outcome={outcome} />);
    expect(screen.getByRole("button", { name: "Details" })).toHaveAttribute("aria-expanded", "false");
  });

  it("shows answer and message outcomes once, by the composer", () => {
    const ui = wrap(<SessionDetail {...base} detail={detail()} outcome={{ action: "answer", requestId: "a1", receipt: receipt("answer", "a1") }} />);
    expect(screen.getAllByText("answer outcome")).toHaveLength(1);
    ui.unmount();
    wrap(<SessionDetail {...base} detail={detail()} outcome={{ action: "message", requestId: "m1", error: "Response lost" }} />);
    expect(screen.getAllByRole("alert")).toHaveLength(1);
  });

  it("keeps loaded earlier pages while Details is open, with no further transcript request", async () => {
    vi.mocked(api.getTranscript).mockImplementation(async (_k, cursor) => cursor === "o-older"
      ? pageOf([msg("001", "owner", "oldest")])
      : pageOf([msg("005", "owner", "newest")], { has_older: true, older_cursor: "o-older" }));
    wrap(<SessionDetail {...base} detail={detail()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Show earlier messages" }));
    expect(await screen.findByText("oldest")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    fireEvent.click(screen.getByRole("button", { name: "Thread" }));
    expect(screen.getByText("oldest")).toBeVisible();
    expect(api.getTranscript).toHaveBeenCalledTimes(2);
  });

  it("Insert forge-resume (in Details) sets a plain-message draft, clears an ask choice and focuses the box", () => {
    const onDraftChange = vi.fn();
    const onChooseAsk = vi.fn();
    wrap(<SessionDetail {...base} onDraftChange={onDraftChange} onChooseAsk={onChooseAsk} chosenAsk={ask.object_key} detail={detail({ asks: [ask] })} />);
    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    fireEvent.click(screen.getByRole("button", { name: /Insert forge-resume/ }));
    expect(onDraftChange).toHaveBeenCalledWith("forge-resume");
    expect(onChooseAsk).toHaveBeenCalledWith(undefined);
    expect(screen.getByLabelText("message")).toHaveFocus();
    expect(screen.getByText("How sending works")).toBeInTheDocument();
  });

  it("keeps ONE draft owner for the park and resolve notes in Details", () => {
    const p = { object_key: "o-" + "c".repeat(32), slug: "alpha", stage: "coding", worker: null, timestamp: "t",
                parked_at: null, parked_reason: null, uncommitted: null, prompt_sha256: null };
    wrap(<SessionDetail {...base} detail={detail({ stage: { ...stage, current_pending: p } })} />);
    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    fireEvent.change(screen.getByLabelText("note alpha/coding"), { target: { value: "hold" } });
    expect(JSON.parse(window.sessionStorage.getItem("forge-web.action-drafts:s-1") || "{}")).toEqual({ [p.object_key]: "hold" });
  });
});
