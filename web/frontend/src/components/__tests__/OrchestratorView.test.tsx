import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";
import * as api from "../../api";
import { Obligations, SummaryPanel, TranscriptPanel } from "../OrchestratorView";
import SessionDetail from "../SessionDetail";
import { useActionDrafts } from "../ActionCards";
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
  return { summary: { state: "idle", activity: "Idle · last turn complete.", progress: null, latest_update: null,
    awaiting_owner: [], queued_count: 0, evidence_at: null, fresh: true, evidence: "exact", ...summary },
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
  return { message_id: id, role, sender_label: null, text, text_state: "full", occurred_at: "2026-09-14T10:00:00Z",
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

function Harness(props: { d: SessionDetailView; onAction?: () => void }) {
  const drafts = useActionDrafts(props.d.identity.key);
  return <Obligations detail={props.d} drafts={drafts} disabled={false} onAction={props.onAction ?? vi.fn()} />;
}

const terminal = (over: Partial<AwaitingOwner> = {}): AwaitingOwner => ({ kind: "terminal", text: "The orchestrator is asking in the terminal: Pick?",
  pane_label: "pane 0", question: "Pick?", options: ["A", "B"], question_count: 2, tool_name: "AskUserQuestion",
  command: null, ask_key: null, evidence: "exact", detail: "Answer in the terminal.", ...over });

beforeEach(() => { vi.resetAllMocks(); window.sessionStorage.clear(); });

describe("SummaryPanel", () => {
  it("renders state, activity, pipeline progress and the latest update as TEXT, never HTML", () => {
    const { container } = render(<SummaryPanel view={orch({ state: "working", activity: "Working on your request.",
      progress: { phase: "running", text: "coding is running for alpha on codex-a · started 3m ago", slug: "alpha",
                  stage: "coding", worker: "codex-a", started_at: null, source_at: null, fresh: true },
      latest_update: { text: "<b>bold</b> result", occurred_at: null, age: "1m ago", text_state: "full",
                       predates_open_turn: false, association: "proved", legacy: false } })} />);
    expect(screen.getByText("Working")).toBeInTheDocument();
    expect(screen.getByText(/coding is running for alpha on codex-a/)).toBeInTheDocument();
    expect(screen.getByText("Latest update")).toBeInTheDocument();
    expect(screen.getByText("<b>bold</b> result")).toBeInTheDocument();
    expect(container.querySelector("b")).toBeNull();
  });

  it("says Last completed turn while a newer turn is open, and labels limited evidence", () => {
    render(<SummaryPanel view={orch({ evidence: "legacy", latest_update: { text: "old", occurred_at: null, age: null,
      text_state: "truncated", predates_open_turn: true, association: "proved", legacy: false } })} />);
    expect(screen.getByText("Last completed turn")).toBeInTheDocument();
    expect(screen.getByText(/Excerpt — the full message is in the Transcript/)).toBeInTheDocument();
    expect(screen.getByText(/Limited evidence/)).toBeInTheDocument();
  });

  it("shows the unconfirmed-activity wording verbatim", () => {
    render(<SummaryPanel view={orch({ state: "unknown", activity: "Turn started at 10:04 · current activity unconfirmed." })} />);
    expect(screen.getByText(/Turn started at 10:04 · current activity unconfirmed\./)).toBeInTheDocument();
  });
});

describe("Obligations", () => {
  it("renders a pane-0 dialog with its question and options and NO approval control", () => {
    render(<Harness d={detail({ orchestrator: orch({ state: "waiting_terminal", awaiting_owner: [terminal()] }) })} />);
    expect(screen.getByText("Terminal required · pane 0")).toBeInTheDocument();
    expect(screen.getByText("A")).toBeInTheDocument();
    expect(screen.getByText("Question 1 of 2")).toBeInTheDocument();
    expect(screen.getByText(/not a Forge ask/)).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("labels worker notices by pane", () => {
    render(<Harness d={detail({ orchestrator: orch({ awaiting_owner: [terminal({ pane_label: "pane 2", question: null, options: [], evidence: "board" })] }) })} />);
    expect(screen.getByText("Terminal required · pane 2")).toBeInTheDocument();
  });

  it("falls back to terminal-required board rows when the orchestrator view is absent (old ActionCards test, moved)", () => {
    const row: BoardItem = { condition: "NEEDS-PERMISSION", row_class: "hot", state: "needs-input", msg: "allow Bash(rm)?",
      slug: null, stage: null, acked: false, session: "forge-x", root: "/p/a", label: "a" };
    render(<Harness d={detail({ orchestrator: null, board_items: [row] })} />);
    expect(screen.getByText("Terminal required")).toBeInTheDocument();
    expect(screen.getByText(/not a Forge ask/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Answer" })).toBeNull();
    expect(screen.queryByLabelText(/^answer /)).toBeNull();
  });

  it("shows a conversational question and points to the composer", () => {
    render(<Harness d={detail({ orchestrator: orch({ awaiting_owner: [{ ...terminal(), kind: "message",
      text: "May be waiting for your reply.", question: "Which table?", detail: "Reply with the composer below." }] }) })} />);
    expect(screen.getByText("May be waiting for your reply.")).toBeInTheDocument();
    expect(screen.getByText("Which table?")).toBeInTheDocument();
  });

  it("renders structured asks once and answers them with the ask handle", () => {
    const onAction = vi.fn();
    const ask = { object_key: "o-" + "a".repeat(32), ask_id: "ask-1", mode: "stage", emitted_at: "t", slug: "s",
      stage: "coding", worker: null, snippet: "Which option?", question_text: "Which option?", text_state: "full" as const,
      text_label: "Saved question", saved_bytes: 1, full_redacted_bytes: 1, actionable: true, ownership_note: "" };
    render(<Harness d={detail({ asks: [ask] })} onAction={onAction} />);
    fireEvent.change(screen.getByLabelText("answer ask-1"), { target: { value: "option a" } });
    fireEvent.click(screen.getByRole("button", { name: "Answer" }));
    expect(onAction).toHaveBeenCalledWith("answer", { ask_key: ask.object_key, text: "option a" });
    expect(screen.getAllByLabelText("answer ask-1")).toHaveLength(1);
  });
});

describe("TranscriptPanel", () => {
  it("fetches once per revision, never on a bare re-render, and labels speakers and delivery", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([
      msg("a", "owner", "please do X", { delivery: "accepted", origin: "dispatch" }),
      msg("b", "orchestrator", "done X"),
      msg("c", "sender", "relay note", { sender_label: "codex-a", delivery: "queued", origin: "dispatch" })]));
    wrap(<TranscriptPanel sessionKey="s-1" view={orch()} />);
    expect(await screen.findByText("please do X")).toBeInTheDocument();
    expect(screen.getByText("You")).toBeInTheDocument();
    expect(screen.getByText("Orchestrator")).toBeInTheDocument();
    expect(screen.getByText("codex-a")).toBeInTheDocument();
    expect(screen.getByText(/received by the orchestrator/)).toBeInTheDocument();
    expect(screen.getByText(/queued · not yet received/)).toBeInTheDocument();
    expect(api.getTranscript).toHaveBeenCalledTimes(1);
    expect(api.getTranscript).toHaveBeenCalledWith("s-1");
  });

  it("refetches only when transcript_revision changes", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([msg("a", "owner", "one")]));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const ui = render(<QueryClientProvider client={client}><TranscriptPanel sessionKey="s-1" view={orch()} /></QueryClientProvider>);
    await screen.findByText("one");
    ui.rerender(<QueryClientProvider client={client}><TranscriptPanel sessionKey="s-1" view={{ ...orch(), collection: "ok" }} /></QueryClientProvider>);
    expect(api.getTranscript).toHaveBeenCalledTimes(1);
    ui.rerender(<QueryClientProvider client={client}><TranscriptPanel sessionKey="s-1" view={orch({}, { transcript_revision: "r2" })} /></QueryClientProvider>);
    await waitFor(() => expect(api.getTranscript).toHaveBeenCalledTimes(2));
  });

  it("labels incomplete coverage as Retained transcript with the exact note", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([], { coverage: "retained",
      coverage_note: "Retained transcript: 1 malformed turn record(s) skipped." }));
    wrap(<TranscriptPanel sessionKey="s-1" view={orch({}, { transcript_coverage: "retained" })} />);
    expect(await screen.findByText("Retained transcript")).toBeInTheDocument();
    expect(await screen.findByText(/1 malformed turn record/)).toBeInTheDocument();   // the heading is already "Retained" from the view prop before the page resolves
  });

  it("marks truncated, snippet, unavailable and unresolved messages", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([
      msg("a", "orchestrator", "x", { text_state: "truncated" }), msg("b", "owner", "y", { text_state: "snippet" }),
      msg("c", "orchestrator", "", { text_state: "unavailable" }), msg("d", "orchestrator", "z", { association: "unresolved" })]));
    wrap(<TranscriptPanel sessionKey="s-1" view={orch()} />);
    expect(await screen.findByText(/Clipped to 64 KiB/)).toBeInTheDocument();
    expect(screen.getByText(/Only a short snippet/)).toBeInTheDocument();
    expect(screen.getByText(/Message text unavailable/)).toBeInTheDocument();
    expect(screen.getByText(/Could not be paired/)).toBeInTheDocument();
  });

  it("loads older pages, keeps order, and resets on cursor_invalid", async () => {
    vi.mocked(api.getTranscript).mockImplementation(async (_k, cursor) => cursor === "o-older"
      ? pageOf([msg("001", "owner", "oldest")])
      : pageOf([msg("005", "owner", "newest")], { has_older: true, older_cursor: "o-older" }));
    wrap(<TranscriptPanel sessionKey="s-1" view={orch()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Load older" }));
    expect(await screen.findByText("oldest")).toBeInTheDocument();
    const items = screen.getAllByRole("listitem").map((li) => li.textContent);
    expect(items[0]).toContain("oldest");
    expect(items[1]).toContain("newest");
    vi.mocked(api.getTranscript).mockImplementation(async (_k, cursor) => {
      if (cursor) throw new api.ApiProblem(409, { code: "cursor_invalid", detail: "x", revision: null, current_object_key: null });
      return pageOf([msg("005", "owner", "newest")], { has_older: true, older_cursor: "o-older" });
    });
    // second wrap: a fresh panel whose first older-page request fails
    wrap(<TranscriptPanel sessionKey="s-2" view={orch()} />);
    const buttons = await screen.findAllByRole("button", { name: "Load older" });
    fireEvent.click(buttons[buttons.length - 1]!);
    expect(await screen.findByText(/reloaded from the newest page/)).toBeInTheDocument();
  });
});

describe("SessionDetail layout", () => {
  const base = { mutationsEnabled: true, draft: "", draftTick: 0, onDraftChange: vi.fn(), onAction: vi.fn(),
                 busy: false, receipt: null, problem: null };

  it("defaults to Summary, keeps diagnostics collapsed, and keeps the composer in both tabs", async () => {
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([]));
    wrap(<SessionDetail {...base} detail={detail()} />);
    expect(screen.getByRole("tab", { name: "Summary" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Reply to orchestrator")).toBeInTheDocument();
    expect(screen.queryByText("Stage facts")).toBeNull();
    expect(screen.queryByRole("button", { name: "Pause" })).toBeNull();
    expect(api.getTranscript).not.toHaveBeenCalled();              // fetched only in its tab
    fireEvent.click(screen.getByRole("tab", { name: "Transcript" }));
    await waitFor(() => expect(api.getTranscript).toHaveBeenCalledTimes(1));
    expect(screen.getByText("Reply to orchestrator")).toBeInTheDocument();
    const toggle = screen.getByRole("button", { name: "Session controls and diagnostics" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(screen.getByText("Stage facts")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pause" })).toBeInTheDocument();
    expect(screen.getByText("Source excerpt")).toBeInTheDocument();
  });

  it("opens the disclosure ONCE per control outcome and shows it there", () => {
    const outcome = { action: "pause", requestId: "req-9", receipt: receipt("pause", "req-9") };
    const ui = wrap(<SessionDetail {...base} detail={detail()} outcome={outcome} />);
    expect(screen.getByRole("button", { name: "Session controls and diagnostics" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("pause outcome")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Session controls and diagnostics" }));
    ui.rerender(<QueryClientProvider client={new QueryClient()}><SessionDetail {...base} detail={{ ...detail(), revision: 2 }} outcome={outcome} /></QueryClientProvider>);
    expect(screen.getByRole("button", { name: "Session controls and diagnostics" })).toHaveAttribute("aria-expanded", "false");
  });

  it("places answer outcomes in the Summary and message outcomes by the composer, once each", () => {
    const answer = { action: "answer", requestId: "a1", receipt: receipt("answer", "a1") };
    const ui = wrap(<SessionDetail {...base} detail={detail()} outcome={answer} />);
    expect(screen.getAllByText("answer outcome")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Session controls and diagnostics" })).toHaveAttribute("aria-expanded", "false");
    ui.unmount();
    wrap(<SessionDetail {...base} detail={detail()} outcome={{ action: "message", requestId: "m1", error: "Response lost" }} />);
    expect(screen.getAllByRole("alert")).toHaveLength(1);
  });

  it("shares ONE draft owner between the obligations ask and the diagnostics notes", () => {
    const p = { object_key: "o-" + "c".repeat(32), slug: "alpha", stage: "coding", worker: null, timestamp: "t",
                parked_at: null, parked_reason: null, uncommitted: null, prompt_sha256: null };
    wrap(<SessionDetail {...base} detail={detail({ stage: { ...stage, current_pending: p } })} />);
    fireEvent.click(screen.getByRole("button", { name: "Session controls and diagnostics" }));
    fireEvent.change(screen.getByLabelText("note alpha/coding"), { target: { value: "hold" } });
    expect(JSON.parse(window.sessionStorage.getItem("forge-web.action-drafts:s-1") || "{}")).toEqual({ [p.object_key]: "hold" });
  });
});
