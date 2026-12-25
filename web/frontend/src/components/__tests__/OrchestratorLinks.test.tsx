/// <reference types="node" />
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync, readdirSync } from "node:fs";
import { resolve } from "node:path";
import type { ReactElement } from "react";
import * as api from "../../api";
import { TranscriptPanel } from "../OrchestratorView";
import SessionDetail from "../SessionDetail";
import type {
  AwaitingOwner, OperationReceipt, OrchestratorView, SessionDetailView, TranscriptMessage, TranscriptPage,
} from "../../types";

// cc-clickable-links: the OrchestratorView wiring — which text gets links (C4), one batched
// resolver per session (D5), and the click round trip through the API (D1/D4).

vi.mock("../../api", async () => {
  const actual = await vi.importActual<typeof api>("../../api");
  return { ...actual, getTranscript: vi.fn(), checkLinks: vi.fn(), postOpenLink: vi.fn(), getOperation: vi.fn() };
});

const stage = { session_pending_stage: null, session_pending_source: "", current_pending: null,
  concurrent_pending: [], parked: [], running: false, running_evidence: "", active_pipeline: "alpha",
  last_stage_completed: null, last_stage_status: null, last_worker: null, next_stage_intent: null,
  context_updated_at: null, board_stages: [], ambiguous: false, ambiguity_detail: "", status_excerpt: null };

function orch(awaiting: AwaitingOwner[] = []): OrchestratorView {
  return { summary: { state: "idle", activity: "Idle", progress: null, latest_update: null, awaiting_owner: awaiting,
    queued_count: 0, evidence_at: null, fresh: true, evidence: "exact",
    live: { state: "idle", line: "Idle", since: null, kind: "none", in_flight_count: 0, observed_at: null,
      observed_by: "records", unknown_reason: null, text_as_of: null, conversation: "current", conversation_note: "" } },
    transcript_messages: 2, transcript_coverage: "complete", transcript_coverage_note: "Beginning of this session.",
    transcript_revision: "r1", collection: "ok" } as OrchestratorView;
}

function detail(over: Partial<SessionDetailView> = {}): SessionDetailView {
  return { revision: 5, generated_at: "2026-12-10T12:00:00Z",
    identity: { key: "s-1", name: "forge-x", root: "/p/a", session_id: "$4", created: "1700000000", label: "a",
                label_source: "root_basename", repo_alias: null, repo_id: null, has_dev: true },
    objective_excerpt: "Build it", objective_source: "Source excerpt", stage, asks: [], board_items: [], feed: [],
    feed_backlog: false, feed_backlog_detail: "", responses: [], sources: [], callbacks: [], ack_scope: null,
    orchestrator: orch(), ...over } as SessionDetailView;
}

function msg(id: string, role: TranscriptMessage["role"], text: string, extra: Partial<TranscriptMessage> = {}): TranscriptMessage {
  return { message_id: id, kind: "message", role, sender_label: null, text, text_state: "full", occurred_at: "2026-12-10T11:59:00Z",
    time_uncertain: false, order_uncertain: false, turn_id: null, dispatch_ids: [], origin: "terminal",
    delivery: null, association: "proved", turn_state: "complete", identity: "exact", sort_key: id, ...extra };
}

const pageOf = (messages: TranscriptMessage[]): TranscriptPage => ({ messages, has_older: false, older_cursor: null,
  coverage: "complete", coverage_note: "Beginning of this session.", transcript_revision: "r1" });

function receipt(over: Partial<OperationReceipt> = {}): OperationReceipt {
  return { operation_id: "i:9", server_instance: "i", request_id: "r", session_key: "s-1", action: "open-link",
    state: "exited", duplicate: false, created_at: "t", finished_at: "t", rc: 0, summary: "Shown in Finder.",
    stdout: "", stderr: "", truncated_output: false,
    components: { recorded: null, delivered: true, cleanup: null, lock_release_state: null, finalize: null,
                  park_result: null, spawn_result: null, ack_outcome: null, ack_applied_count: null,
                  offers_redispatch: false }, uncertainty: "", ...over };
}

function wrap(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
  return { ...view, client,
    rerenderWith: (next: ReactElement) => view.rerender(<QueryClientProvider client={client}>{next}</QueryClientProvider>) };
}

/** Confirms exactly these candidates; everything else names nothing. */
function confirm(kinds: Record<string, "file" | "directory">) {
  vi.mocked(api.checkLinks).mockImplementation(async (_key, candidates) => ({
    results: Object.fromEntries(candidates.map((c) => [c, kinds[c] ?? null])) }));
}

const ORCH_TEXT = "Done. See https://example.com/pr/1, the folder /p/a/docs, the file web/backend/app.py:12 and and/or.";

beforeEach(() => {
  vi.mocked(api.getTranscript).mockReset();
  vi.mocked(api.checkLinks).mockReset();
  vi.mocked(api.postOpenLink).mockReset();
  vi.mocked(api.getOperation).mockReset();
});

describe("OrchestratorView links", () => {
  it("links orchestrator text only — never the owner's or another sender's (C4)", async () => {
    confirm({ "/p/a/docs": "directory", "web/backend/app.py:12": "file", "/p/a/owner": "directory" });
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([
      msg("1", "owner", "Please look at https://owner.test and /p/a/owner"),
      msg("2", "sender", "From a worker: https://sender.test /p/a/owner"),
      msg("3", "orchestrator", ORCH_TEXT),
    ]));
    wrap(<TranscriptPanel detail={detail()} />);
    expect(await screen.findByRole("button", { name: "Open folder /p/a/docs in Finder" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Show web/backend/app.py:12 in Finder" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open https://example.com/pr/1 in browser" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /owner\.test|sender\.test|\/p\/a\/owner/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /and\/or/ })).toBeNull();               // C3
    expect(api.checkLinks).toHaveBeenCalledTimes(1);
    expect(api.checkLinks).toHaveBeenCalledWith("s-1", ["/p/a/docs", "web/backend/app.py:12", "and/or"]);
  });

  it("links interim updates and the orchestrator's open question", async () => {
    confirm({ "/p/a/docs": "directory", "web/x.py": "file" });
    const question: AwaitingOwner = { kind: "message", text: "Which?", pane_label: null,
      question: "Should I edit web/x.py?", options: [], question_count: null, tool_name: null, command: null,
      ask_key: null, answerable: false, dialog_id: null, evidence: "exact", detail: "" } as AwaitingOwner;
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([
      msg("1", "orchestrator", "Working in /p/a/docs\nmore", { kind: "interim", message_id: "t:1:m:1" }),
    ]));
    wrap(<TranscriptPanel detail={detail({ orchestrator: orch([question]) })} />);
    fireEvent.click(await screen.findByRole("button", { name: /1 step$/ }));
    expect(await screen.findByRole("button", { name: "Open folder /p/a/docs in Finder" })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Show web/x.py in Finder" })).toBeInTheDocument();
  });

  it("renders tables in matched turns, expanded interims and unmatched questions without resolving cells", async () => {
    const table = (label: string) => `${label} | Path | URL\n- | - | -\nReady | /p/a/inert | https://cell.test`;
    const question = (text: string): AwaitingOwner => ({
      kind: "message", text, question: text, pane_label: null, options: [],
      question_count: null, tool_name: null, command: null, ask_key: null,
      answerable: false, dialog_id: null, evidence: "exact", detail: "",
    });
    const matched = table("Matched turn") + "\nShould I continue?";
    const unmatched = table("Unmatched prompt") + "\nWhich option?";
    confirm({ "/p/a/prose": "directory", "/p/a/inert": "file" });
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([
      msg("1", "orchestrator", "Working in /p/a/prose\n" + table("Interim"), { kind: "interim", message_id: "t:1:m:1" }),
      msg("2", "orchestrator", matched),
    ]));
    const { container } = wrap(<TranscriptPanel detail={detail({ orchestrator: orch([question(matched), question(unmatched)]) })} />);
    const thread = container.querySelector<HTMLElement>(".transcript-list")!;
    await within(thread).findByRole("columnheader", { name: "Matched turn" });
    const turn = container.querySelector<HTMLElement>(".message.asking")!;
    expect(within(turn).getByRole("table")).toBeInTheDocument();
    expect(within(turn).getByText("Should I continue?").closest("table")).toBeNull();
    const prompt = container.querySelector<HTMLElement>(".open-item.asking")!;
    expect(within(prompt).getByRole("columnheader", { name: "Unmatched prompt" })).toBeInTheDocument();
    const interim = container.querySelector<HTMLElement>(".work-log")!;
    fireEvent.click(within(interim).getByRole("button", { name: /1 step$/ }));
    expect(within(interim).getByRole("columnheader", { name: "Interim" })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Open folder /p/a/prose in Finder" })).toBeInTheDocument();
    expect(api.checkLinks).toHaveBeenCalledExactlyOnceWith("s-1", ["/p/a/prose"]);
    expect(screen.queryByRole("button", { name: /cell\.test|inert/ })).toBeNull();
  });

  it("asks once for every message together, and never again on polls (D5)", async () => {
    confirm({ "/p/a/one": "directory", "/p/a/two": "directory", "/p/a/three": "directory" });
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([
      msg("1", "orchestrator", "first /p/a/one"), msg("2", "orchestrator", "second /p/a/two"),
      msg("3", "orchestrator", "third /p/a/three and/or"),
    ]));
    const ui = wrap(<TranscriptPanel detail={detail()} />);
    await screen.findByRole("button", { name: "Open folder /p/a/three in Finder" });
    for (let poll = 0; poll < 4; poll += 1) {
      ui.rerenderWith(<TranscriptPanel detail={detail({ generated_at: `2026-12-10T12:00:0${poll}Z`, revision: 6 + poll })} />);
    }
    await new Promise((r) => setTimeout(r, 60));
    expect(api.checkLinks).toHaveBeenCalledTimes(1);
    expect(vi.mocked(api.checkLinks).mock.calls[0]![1]).toEqual(["/p/a/one", "/p/a/two", "/p/a/three", "and/or"]);
  });

  it("a click posts the target with the revision on screen and the server instance; a refusal shows inline", async () => {
    confirm({ "web/backend/app.py:12": "file" });
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([msg("3", "orchestrator", ORCH_TEXT)]));
    vi.mocked(api.postOpenLink).mockResolvedValueOnce(receipt())
      .mockRejectedValueOnce(new api.ApiProblem(409, { code: "mutations_disabled",
        detail: "read-only: the launcher disabled mutations", revision: null, current_object_key: null }));
    const ui = wrap(<TranscriptPanel detail={detail()} />);
    ui.client.setQueryData(["fleet"], { server_instance: "inst-1" });     // what App's fleet poll holds
    ui.rerenderWith(<TranscriptPanel detail={detail({ revision: 8 })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Show web/backend/app.py:12 in Finder" }));
    await waitFor(() => expect(api.postOpenLink).toHaveBeenCalledTimes(1));
    expect(api.postOpenLink).toHaveBeenCalledWith("s-1", expect.objectContaining({
      kind: "path", target: "web/backend/app.py:12", revision: 8, expected_server_instance: "inst-1",
      request_id: expect.any(String) }));
    fireEvent.click(screen.getByRole("button", { name: "Open https://example.com/pr/1 in browser" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("read-only: the launcher disabled mutations");
    expect(vi.mocked(api.postOpenLink).mock.calls[1]![1]).toEqual(expect.objectContaining({
      kind: "url", target: "https://example.com/pr/1" }));
  });

  it("without a fleet snapshot a click sends expected_server_instance null, never an empty string", async () => {
    confirm({});
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([msg("3", "orchestrator", "See https://example.com/pr/1")]));
    vi.mocked(api.postOpenLink).mockResolvedValueOnce(receipt({ summary: "Opened in your default browser." }));
    wrap(<TranscriptPanel detail={detail()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Open https://example.com/pr/1 in browser" }));
    await waitFor(() => expect(api.postOpenLink).toHaveBeenCalledTimes(1));
    expect(vi.mocked(api.postOpenLink).mock.calls[0]![1].expected_server_instance).toBeNull();
  });

  it("the details panel and an action receipt stay plain text (C4)", async () => {
    confirm({ "/p/a": "directory" });
    vi.mocked(api.getTranscript).mockResolvedValue(pageOf([msg("3", "orchestrator", "Root is /p/a")]));
    const props = { mutationsEnabled: true, draft: "", draftTick: 0, onDraftChange: vi.fn(), onAction: vi.fn(),
                    busy: false, receipt: null, problem: null };
    const outcome = { action: "spawn", requestId: "p1", receipt: receipt({ action: "spawn",
      summary: "Spawned at /p/a, see https://example.com", stdout: "SPAWNED @forge-x root=/p/a" }) };
    const { container } = wrap(<SessionDetail {...props} detail={detail()} outcome={outcome} />);
    expect(await screen.findByRole("button", { name: "Open folder /p/a in Finder" })).toBeInTheDocument();  // not vacuous
    expect(container.querySelector(".composer-dock")?.textContent).toContain("Spawned at /p/a");
    expect(container.querySelector(".composer-dock .rich-link")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    const panel = screen.getByRole("region", { name: "Details" });
    expect(panel.textContent).toContain("/p/a");
    expect(panel.querySelector(".rich-link")).toBeNull();
  });

  it("only OrchestratorView hands RichText a links context (C4)", () => {
    const dir = resolve(process.cwd(), "src/components");
    const passing = readdirSync(dir).filter((f) => f.endsWith(".tsx"))
      .filter((f) => /<RichText[^>]*\blinks=/.test(readFileSync(resolve(dir, f), "utf8")));
    expect(passing).toEqual(["OrchestratorView.tsx"]);
  });
});
