import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import * as api from "../../api";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import SessionDetail, { ContextDisclosure, ContextMeters } from "../SessionDetail";
import EndSession from "../EndSession";
import { awaiting, makeAsk, makeDetail, makeInitiative, makeMessage, makeReceipt, orchestrator, stageFacts } from "../../test-fixtures";
import type { PaneContext, SessionDetailView } from "../../types";

vi.mock("../../api", async () => {
  const actual = await vi.importActual<typeof import("../../api")>("../../api");
  return { ...actual, getTranscript: vi.fn().mockResolvedValue({ messages: [], has_older: false, older_cursor: null, coverage: "complete", coverage_note: "", transcript_revision: "r" }) };
});

function mount(onAction = vi.fn()) {
  const detail = makeDetail("a", { orchestrator: orchestrator() });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SessionDetail detail={detail} mutationsEnabled={true} onAction={onAction} busy={false}
        draft="" onDraftChange={() => undefined} outcome={null} draftTick={0} receipt={null} problem={null} />
    </QueryClientProvider>,
  );
  return onAction;
}

describe("Clear context", () => {
  it("asks once before sending, and sends the clear action only after confirming", () => {
    const onAction = mount();
    fireEvent.click(screen.getByRole("button", { name: "Session actions" }));
    fireEvent.click(screen.getByRole("button", { name: "Clear context" }));
    expect(onAction).not.toHaveBeenCalled();
    expect(screen.getByText("The orchestrator will forget this conversation.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear it" }));
    expect(onAction).toHaveBeenCalledWith("clear", { control: "clear" });
    expect(screen.getByRole("button", { name: "Session actions" })).toHaveFocus();
  });

  it("sends nothing when the owner keeps the context", () => {
    const onAction = mount();
    fireEvent.click(screen.getByRole("button", { name: "Session actions" }));
    fireEvent.click(screen.getByRole("button", { name: "Clear context" }));
    fireEvent.click(screen.getByRole("button", { name: "Keep it" }));
    expect(onAction).not.toHaveBeenCalled();
  });
});

describe("Session actions", () => {
  it("posts Stop once for the active pane and restores focus on Escape", () => {
    const onAction = mount();
    const trigger = screen.getByRole("button", { name: "Session actions" });
    fireEvent.click(trigger);
    const stop = screen.getByRole("button", { name: "Stop pipeline" });
    stop.focus();
    fireEvent.keyDown(stop, { key: "Escape" });
    expect(trigger).toHaveFocus();
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(onAction).not.toHaveBeenCalled();
    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole("button", { name: "Stop pipeline" }));
    expect(onAction).toHaveBeenCalledExactlyOnceWith("stop", { control: "stop" });
  });

  it("keeps read-only actions disabled and dismisses the menu on an outside pointer", () => {
    render(pane(makeDetail("a"), undefined, { mutationsEnabled: false }));
    const trigger = screen.getByRole("button", { name: "Session actions" });
    fireEvent.click(trigger);
    expect(screen.getByRole("button", { name: "Stop pipeline" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Clear context" })).toBeDisabled();
    fireEvent.pointerDown(screen.getByRole("textbox", { name: "message" }));
    expect(trigger).toHaveAttribute("aria-expanded", "false");
  });
});

describe("Question tray", () => {
  it("T-UI-DISMISS-READONLY-PANEL keeps the tray outside the conversation and gates read-only dismiss", async () => {
    const onAction = vi.fn();
    const asks = [
      makeAsk("actionable", { question_text: "a".repeat(5000) }),
      makeAsk("actionable-2", { question_text: "b".repeat(5000) }),
      makeAsk("readonly", { question_text: "c".repeat(5000), actionable: false, ownership_note: "No session." }),
    ];
    const readOnly = asks[2]!;
    vi.mocked(api.getTranscript).mockResolvedValueOnce({
      messages: [makeMessage("first", "owner", "First"), makeMessage("newest", "orchestrator", "Newest transcript message")],
      has_older: false, older_cursor: null, coverage: "complete", coverage_note: "", transcript_revision: "tray-r1",
    });
    const detail = makeDetail("a", { orchestrator: orchestrator(), asks });
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { container, rerender } = render(
      <QueryClientProvider client={queryClient}>
        <SessionDetail detail={detail} mutationsEnabled onAction={onAction} busy={false}
          draft="" onDraftChange={() => undefined} outcome={null} draftTick={0} receipt={null} problem={null} />
      </QueryClientProvider>,
    );
    const tray = container.querySelector(".question-tray")!;
    expect(tray).not.toBeNull();
    expect(container.querySelector(".conversation")!.contains(tray)).toBe(false);
    await waitFor(() => expect(container.querySelector(".transcript-list")!.lastElementChild)
      .toHaveTextContent("Newest transcript message"));
    const actionablePres = Array.from(tray.querySelectorAll("pre"));
    expect(actionablePres).toHaveLength(2);
    for (const pre of actionablePres) expect(pre.closest("details")!.hasAttribute("open")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    const readOnlyPres = Array.from(container.querySelectorAll("pre"));
    expect(readOnlyPres).toHaveLength(1);
    for (const pre of readOnlyPres) {
      const details = pre.closest("details")!;
      expect(details).not.toBeNull();
      expect(details.hasAttribute("open")).toBe(false);
    }
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(onAction).toHaveBeenCalledWith("dismiss", { ask_key: readOnly.object_key });
    rerender(
      <QueryClientProvider client={queryClient}>
        <SessionDetail detail={detail} mutationsEnabled={false} onAction={onAction} busy={false}
          draft="" onDraftChange={() => undefined} outcome={null} draftTick={0} receipt={null} problem={null} />
      </QueryClientProvider>,
    );
    const details = screen.getByRole("region", { name: "Details" });
    const readOnlyDismiss = Array.from(details.querySelectorAll("button"))
      .find((button) => button.textContent === "Dismiss");
    expect(readOnlyDismiss).toBeDisabled();
  });
});

describe("Delivery outcome", () => {
  it("folds routine dispatch stderr into a footer and shows the full technical record on one click", () => {
    const stderr = "dispatch_id=cc-20261222T181207Z-8daf44 mode=pointer";
    const summaryText = "Delivered to pane 0 (cleanup=not-applicable).";
    const { container } = render(pane(makeDetail("a"), undefined, { outcome: {
      action: "message", requestId: "rid", receipt: makeReceipt({
        stdout: "dispatch record", stderr, summary: summaryText,
        components: { ...makeReceipt().components, cleanup: "not-applicable" },
      }),
    } }));
    const summary = screen.getByText("Message delivered");
    expect(summary.closest(".composer-dock")).toBeInTheDocument();
    expect(summary).toBeVisible();
    expect(container.querySelector(".composer-dock > .dock-outcome")).toBeNull();
    expect(screen.getByText(summaryText)).not.toBeVisible();
    fireEvent.click(summary);
    expect(screen.getByText(summaryText)).toBeVisible();
    expect(screen.getByText("Technical record")).toBeVisible();
    expect(screen.getByText("dispatch record")).toBeVisible();
    expect(screen.getByText(stderr)).toBeVisible();
  });

  it("keeps a duplicate confirmed delivery on the full card", () => {
    render(pane(makeDetail("a"), undefined, { outcome: {
      action: "message", requestId: "rid", receipt: makeReceipt({ duplicate: true }),
    } }));
    expect(screen.queryByText("Message delivered")).toBeNull();
    expect(screen.getByRole("heading", { name: /Message: delivered.*duplicate request/ })).toBeVisible();
  });

  it.each([
    { state: "queued" as const },
    { state: "refused" as const },
    { rc: 1 },
    { uncertainty: "Reconciliation needed" },
    { stderr: "Delivery emitted a warning" },
    { truncated_output: true },
    { components: { ...makeReceipt().components, delivered: false, offers_redispatch: true } },
    { components: { ...makeReceipt().components, cleanup: "failed" as const } },
    { components: { ...makeReceipt().components, cleanup: "unknown" as const } },
  ])("keeps an exceptional receipt expanded (%o)", (override) => {
    render(pane(makeDetail("a"), undefined, { outcome: {
      action: "message", requestId: "rid", receipt: makeReceipt(override),
    } }));
    expect(screen.queryByText("Message delivered")).toBeNull();
    expect(screen.getByText("Delivered to pane 0.")).toBeVisible();
  });

  it("explicitly chooses a worker ask and opens its answer area before any send", () => {
    const choose = vi.fn();
    const action = vi.fn();
    const ask = makeAsk("worker-1", { worker: "codex-a" });
    const { rerender } = render(pane(makeDetail("a", { asks: [ask] }), undefined, { onChooseAsk: choose, onAction: action }));
    expect(screen.queryByRole("button", { name: /Answer .* instead/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Answer" }));
    expect(choose).toHaveBeenCalledExactlyOnceWith(ask.object_key);
    rerender(pane(makeDetail("a", { asks: [ask] }), undefined, { onChooseAsk: choose, onAction: action, chosenAsk: ask.object_key }));
    expect(screen.getByRole("textbox", { name: "Your answer to codex-a" })).toHaveFocus();
    expect(action).not.toHaveBeenCalled();
  });
});

describe("ContextMeters", () => {
  it("shows percent used per pane, flags a nearly full pane, and dashes an unreadable one", () => {
    render(<ContextMeters panes={[
      { pane: 0, label: "orchestrator", used_pct: 27, tokens: "268k" },
      { pane: 3, label: "codex-a", used_pct: 85, tokens: null },
      { pane: 4, label: "codex-b", used_pct: null, tokens: null },
    ]} />);
    expect(screen.getByTitle("orchestrator: 27% of its context used (268k tokens)")).toHaveTextContent("27%");
    expect(screen.getByTitle("codex-a: 85% of its context used")).toHaveClass("context-high");
    expect(screen.getByTitle("codex-b: context usage could not be read from this pane")).toHaveTextContent("–");
  });

  it("renders nothing when no pane was read", () => {
    const { container } = render(<ContextMeters panes={[]} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("keeps a measured zero as 0%, and names an unreadable value for assistive technology", () => {
    render(<ContextMeters panes={[
      { pane: 3, label: "codex-a", used_pct: 0, tokens: null },
      { pane: 4, label: "codex-b", used_pct: null, tokens: null },
    ]} />);
    const zero = screen.getByTitle("codex-a: 0% of its context used");
    expect(zero).toHaveTextContent("0%");
    expect(zero).toHaveClass("context-ok");
    expect(zero.querySelector(".context-fill")).toHaveStyle({ width: "0%" });
    const unread = screen.getByTitle("codex-b: context usage could not be read from this pane");
    expect(unread).toHaveClass("context-unknown");
    expect(unread).not.toHaveTextContent("0%");
    expect(unread.querySelector(".fi-sr-only")).toHaveTextContent("unavailable");
  });
});

const PANES: PaneContext[] = [
  { pane: 0, label: "orchestrator", used_pct: 17, tokens: "170k" },
  { pane: 2, label: "claude-sonnet", used_pct: 85, tokens: "850k" },
  { pane: 3, label: "codex-a", used_pct: 0, tokens: null },
  { pane: 4, label: "codex-b", used_pct: null, tokens: null },
];

describe("ContextDisclosure (C7)", () => {
  it("is collapsed by default, names the orchestrator's reading, and keeps the meters behind it", () => {
    const { container } = render(<ContextDisclosure panes={PANES} open={false} onOpenChange={vi.fn()} />);
    const details = container.querySelector(".context-disclosure")!;
    const button = screen.getByRole("button", { name: "Context used · 17%" });
    expect(details).toHaveAttribute("hidden");
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(button).toHaveAttribute("aria-controls", details.id);
    expect(screen.getByLabelText("Context used per pane")).not.toBeVisible();
  });

  it("expanded, shows every pane's label, percent, high and missing markers and token detail", () => {
    render(<ContextDisclosure panes={PANES} open onOpenChange={vi.fn()} />);
    expect(screen.getByLabelText("Context used per pane")).toBeVisible();
    expect(screen.getByTitle("orchestrator: 17% of its context used (170k tokens)")).toHaveTextContent("17%");
    expect(screen.getByTitle("claude-sonnet: 85% of its context used (850k tokens)")).toHaveClass("context-high");
    expect(screen.getByTitle("codex-a: 0% of its context used")).toHaveTextContent("0%");
    expect(screen.getByTitle("codex-b: context usage could not be read from this pane")).toHaveTextContent("–");
  });

  it("uses an unavailable label for an unreadable orchestrator, including when pane 0 is absent", () => {
    const unread = render(<ContextDisclosure panes={[{ ...PANES[0]!, used_pct: null, tokens: null }]} open={false} onOpenChange={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Context used · Unavailable" })).toBeInTheDocument();
    unread.unmount();
    render(<ContextDisclosure panes={PANES.slice(1)} open={false} onOpenChange={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Context used · Unavailable" })).toBeInTheDocument();
  });

  it("measured zero for the orchestrator stays 0%", () => {
    render(<ContextDisclosure panes={[PANES[1]!, { ...PANES[0]!, used_pct: 0 }]} open={false} onOpenChange={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Context used · 0%" })).toBeInTheDocument();
  });

  it("is absent when the session has no pane readings", () => {
    const { container } = render(<ContextDisclosure panes={[]} open onOpenChange={vi.fn()} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("reports a pointer toggle to its owner", async () => {
    const onOpenChange = vi.fn();
    render(<ContextDisclosure panes={PANES} open={false} onOpenChange={onOpenChange} />);
    fireEvent.click(screen.getByRole("button", { name: /^Context used/ }));
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(true));
  });
});

const props = { mutationsEnabled: true, onAction: vi.fn(), busy: false, draft: "", onDraftChange: () => undefined,
  outcome: null, draftTick: 0, receipt: null, problem: null };
function pane(detail: SessionDetailView, client = new QueryClient({ defaultOptions: { queries: { retry: false } } }), extra = {}) {
  return <QueryClientProvider client={client}><SessionDetail detail={detail} {...props} {...extra} /></QueryClientProvider>;
}

it("focuses Actions for a new Details outcome and respects closing it", () => {
  const detail = makeDetail("a");
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onDetailsOpen = vi.fn();
  const requestId = "details-resolve-focus";
  const resolved = { action: "resolve", requestId, receipt: makeReceipt({ action: "resolve", request_id: requestId, summary: "Resolved." }) };
  const { rerender } = render(pane(detail, client, { onDetailsOpen }));
  expect(screen.queryByRole("region", { name: "Details" })).not.toBeInTheDocument();

  rerender(pane(detail, client, { onDetailsOpen, outcome: resolved }));
  const actions = screen.getByRole("region", { name: "Actions" });
  expect(actions).toHaveFocus();
  expect(actions).toHaveTextContent("Resolved.");

  fireEvent.click(screen.getByRole("button", { name: "Thread" }));
  rerender(pane(detail, client, { onDetailsOpen, outcome: { ...resolved } }));
  expect(screen.queryByRole("region", { name: "Details" })).not.toBeInTheDocument();
  expect(onDetailsOpen).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Details" }));
  expect(screen.getByRole("region", { name: "Actions" })).not.toHaveFocus();

  const failed = { action: "ack", requestId: "details-ack-focus", error: "Acknowledgement failed." };
  rerender(pane(detail, client, { onDetailsOpen, outcome: failed }));
  expect(screen.getByRole("region", { name: "Actions" })).toHaveFocus();
  expect(screen.getByRole("alert")).toHaveTextContent("Acknowledgement failed.");
});

describe("Session pane layout (command-center-activity-banner)", () => {
  it("orders header, banner, a collapsed Context used, the conversation and the composer, with the banner outside the transcript", async () => {
    const { container } = render(pane(makeDetail("a", { pane_context: PANES })));
    const order = [".session-head", ".activity-banner", ".context-disclosure", ".conversation", ".composer-dock"]
      .map((selector) => container.querySelector(selector)!);
    for (const el of order) expect(el).not.toBeNull();
    for (let i = 1; i < order.length; i += 1) {
      expect(order[i - 1]!.compareDocumentPosition(order[i]!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    expect(container.querySelector(".conversation")!.contains(order[1]!)).toBe(false);
    expect(container.querySelector(".context-disclosure")).toHaveAttribute("hidden");
    expect(container.querySelector(".summary-strip, .stage-line")).toBeNull();     // replaced, not duplicated
    await waitFor(() => expect(api.getTranscript).toHaveBeenCalled());
  });

  it("omits Context used when the session has no pane readings", () => {
    render(pane(makeDetail("a", { pane_context: [] })));
    expect(screen.queryByRole("button", { name: /^Context used/ })).toBeNull();
    expect(screen.getByRole("button", { name: /Orchestrator activity/i })).toBeInTheDocument();
  });

  it("opens activity without resetting the app's Context preference when pane data is absent", () => {
    const onContextOpenChange = vi.fn();
    render(pane(makeDetail("a", { pane_context: [] }), undefined, { contextOpen: true, onContextOpenChange }));
    fireEvent.click(screen.getByRole("button", { name: /^Orchestrator activity/ }));
    expect(screen.getByRole("region", { name: "Orchestrator activity" })).toBeVisible();
    expect(onContextOpenChange).not.toHaveBeenCalled();
  });

  it("without an owner, keeps its own disclosure choice across a poll", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const ui = render(pane(makeDetail("a", { pane_context: PANES }), client));
    fireEvent.click(screen.getByRole("button", { name: /^Context used/ }));
    await waitFor(() => expect(ui.container.querySelector(".context-disclosure")).not.toHaveAttribute("hidden"));
    ui.rerender(pane(makeDetail("a", { revision: 2, pane_context: PANES.map((p) => ({ ...p, used_pct: p.used_pct === null ? null : p.used_pct + 1 })) }), client));
    expect(ui.container.querySelector(".context-disclosure")).not.toHaveAttribute("hidden");
    expect(screen.getByRole("button", { name: "Context used · 18%" })).toBeInTheDocument();
  });

  it("follows the owner's choice when App holds it (the keyed remount of a session switch)", async () => {
    const onContextOpenChange = vi.fn();
    const first = render(pane(makeDetail("a", { pane_context: PANES }), undefined, { contextOpen: true, onContextOpenChange }));
    expect(first.container.querySelector(".context-disclosure")).not.toHaveAttribute("hidden");
    first.unmount();
    const second = render(pane(makeDetail("b", { pane_context: PANES }), undefined, { contextOpen: true, onContextOpenChange }));
    expect(second.container.querySelector(".context-disclosure")).not.toHaveAttribute("hidden");
    fireEvent.click(screen.getByRole("button", { name: /^Context used/ }));
    await waitFor(() => expect(onContextOpenChange).toHaveBeenCalledWith(false));
  });

  it("acceptance 5: a banner-only update adds no rows, fetches no transcript and keeps the reader's place", async () => {
    vi.mocked(api.getTranscript).mockReset().mockResolvedValue({ messages: [makeMessage("m1", "owner", "First"),
      makeMessage("m2", "orchestrator", "Second")], has_older: false, older_cursor: null, coverage: "complete",
      coverage_note: "Beginning of this session.", transcript_revision: "r1" });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const before = makeDetail("a", { orchestrator: orchestrator({ state: "idle" }) });
    const ui = render(pane(before, client));
    await waitFor(() => expect(ui.container.querySelectorAll(".transcript-list > li")).toHaveLength(2));
    const box = ui.container.querySelector(".conversation") as HTMLElement;
    const geo = { top: 0 };
    Object.defineProperty(box, "scrollHeight", { configurable: true, get: () => 2000 });
    Object.defineProperty(box, "clientHeight", { configurable: true, get: () => 300 });
    Object.defineProperty(box, "scrollTop", { configurable: true, get: () => geo.top, set: (v: number) => { geo.top = v; } });
    geo.top = 250;                                                              // the owner scrolled up to read
    box.dispatchEvent(new Event("scroll"));
    ui.rerender(pane({ ...before, revision: 2, orchestrator: orchestrator({ state: "working",
      live: { ...orchestrator().summary.live, state: "working", line: "Running a command: pytest -q", kind: "tool", observed_by: "hook" } }) }, client));
    expect(screen.getByRole("button", { name: /Orchestrator activity · Working/ })).toHaveTextContent("Running a command: pytest -q");
    expect(ui.container.querySelectorAll(".transcript-list > li")).toHaveLength(2);
    expect(api.getTranscript).toHaveBeenCalledTimes(1);
    expect(ui.container.querySelector(".conversation")).toBe(box);               // not remounted
    expect(geo.top).toBe(250);
  });

  it("dates a retained view's last observation with the poll clock App passes", () => {
    const stale = makeDetail("a", { generated_at: "2026-12-04T11:50:00Z", orchestrator: orchestrator({ state: "idle",
      live: { ...orchestrator().summary.live, state: "idle", line: "Idle · last turn complete.", observed_by: "hook",
        observed_at: "2026-12-04T11:49:00Z" } }, { collection: "stale" }) });
    render(pane(stale, undefined, { now: "2026-12-04T12:00:00Z" }));
    fireEvent.click(screen.getByRole("button", { name: /Orchestrator activity/i }));
    expect(screen.getByText(/Last observed 11m ago/)).toBeVisible();
  });

  it("acceptance 5: fresh and stale banners leave Transcript / Retained transcript and the exact note to the history data", async () => {
    vi.mocked(api.getTranscript).mockReset().mockResolvedValue({ messages: [], has_older: false, older_cursor: null,
      coverage: "retained", coverage_note: "Retained transcript: 1 malformed turn record was skipped.", transcript_revision: "r1" });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const fresh = makeDetail("a", { orchestrator: orchestrator({ state: "idle" }) });
    const ui = render(pane(fresh, client));
    expect(await screen.findByRole("heading", { name: "Retained transcript" })).toBeInTheDocument();
    expect(screen.getByText("1 malformed turn record was skipped.")).toBeInTheDocument();
    ui.rerender(pane({ ...fresh, orchestrator: orchestrator({ state: "idle" }, { collection: "stale" }) }, client));
    expect(screen.getByText(/^Last known · Idle$/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Retained transcript" })).toBeInTheDocument();
    expect(screen.getByText("1 malformed turn record was skipped.")).toBeInTheDocument();
    expect(api.getTranscript).toHaveBeenCalledTimes(1);
  });
});

describe("Details keeps what the summary strip used to show", () => {
  it("shows the objective, and the full latest captured reply as text with its age and note", () => {
    const reply = `<b>bold</b> result\n${"and a long second line ".repeat(10)}end`;          // multi-line, > 160 chars
    const d = makeDetail("a", { objective_excerpt: "Build the banner", objective_source: "Source excerpt: problem-statement.md",
      orchestrator: orchestrator({ latest_update: { text: reply, occurred_at: null, age: "1m ago", text_state: "truncated",
        predates_open_turn: true, association: "proved", legacy: false } }) });
    const { container } = render(pane(d));
    expect(container.querySelector(".session-summary")).not.toHaveTextContent("bold");
    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    const details = screen.getByRole("region", { name: "Details" });
    expect(details).toHaveTextContent("Build the banner");
    expect(container.querySelector(".latest-reply")!.textContent).toBe(reply);         // not clipped to one line
    expect(container.querySelector(".details-panel b")).toBeNull();
    expect(details).toHaveTextContent("Captured 1m ago · Sent before the work now in progress.");
  });

  it("says when no reply has been captured", () => {
    render(pane(makeDetail("a", { stage: stageFacts({ active_pipeline: "alpha" }) })));
    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    expect(screen.getByText("No reply captured yet.")).toBeInTheDocument();
  });
});

describe("Initiative strip in the pane (cc-initiative-progress-bar S11)", () => {
  const UNREADABLE: PaneContext[] = [{ pane: 0, label: "orchestrator", used_pct: 31, tokens: null },
    { pane: 4, label: "codex-b", used_pct: null, tokens: null }];

  it("names the initiative in the header (title attribute) and leaves a plan-less header as it was", () => {
    const { container, unmount } = render(pane(makeDetail("a", { initiative: makeInitiative(), stage: stageFacts({ active_pipeline: "alpha" }) })));
    const head = container.querySelector(".session-pipeline")!;
    expect(head).toHaveTextContent(/^qf$/);
    expect(head).toHaveAttribute("title", "Quick fix");
    unmount();
    const plain = render(pane(makeDetail("a", { stage: stageFacts({ active_pipeline: "alpha" }) })));
    const plainHead = plain.container.querySelector(".session-pipeline")!;
    expect(plainHead).toHaveTextContent(/^alpha$/);
    expect(plainHead.hasAttribute("title")).toBe(false);
  });

  it("sits inside the summary block after the End panel and before the activity banner, in no new grid row", () => {
    const { container } = render(pane(makeDetail("a", { initiative: makeInitiative() }), undefined,
      { endPanel: <div className="end-panel-probe">end</div> }));
    const summary = container.querySelector(".session-summary")!;
    const kids = Array.from(summary.children).map((el) => el.className.split(" ")[0]);
    expect(kids.slice(0, 3)).toEqual(["end-panel-probe", "initiative-area", "session-readouts"]);
    expect(container.querySelector(".session-view")!.children[1]).toBe(summary);       // still the second grid row
  });

  it("keeps the question tray, the composer, Context and the banner working with a strip present", () => {
    const onAction = vi.fn();
    const detail = makeDetail("a", { initiative: makeInitiative(), pane_context: UNREADABLE,
      stage: stageFacts({ session_pending_stage: "coding" }),
      orchestrator: orchestrator({ state: "waiting_terminal", awaiting_owner: [awaiting("terminal", { question_count: 2 })] }) });
    const { container } = render(pane(detail, undefined, { onAction, draft: "a reply" }));
    expect(screen.getByText("Question 1 of 2")).toBeInTheDocument();
    expect(container.querySelector(".initiative-meta")).toHaveTextContent("1 of 3 steps");
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onAction).toHaveBeenCalledWith("message", { text: "a reply" });
    const activity = screen.getByRole("button", { name: /Orchestrator activity/i });
    fireEvent.click(activity);
    expect(container.querySelector(".activity-pending")).toHaveTextContent("coding");
    expect(activity).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(screen.getByRole("button", { name: /^Context used/ }));
    expect(container.querySelector(".context-meters")).toBeVisible();
    expect(activity).toHaveAttribute("aria-expanded", "false");
  });

  it("leaves the context meters exactly as they were with, without and with an unreadable initiative (outside C6)", () => {
    const meters = (initiative: SessionDetailView["initiative"] | "absent") => {
      const over: Partial<SessionDetailView> = { pane_context: UNREADABLE };
      if (initiative !== "absent") over.initiative = initiative;
      const { container, unmount } = render(<ContextMeters panes={UNREADABLE} />);
      const isolated = container.innerHTML;
      unmount();
      const full = render(pane(makeDetail("a", over), undefined, { contextOpen: true }));
      const html = full.container.querySelector(".context-meters")!.outerHTML;
      expect(screen.getByTitle("codex-b: context usage could not be read from this pane")).toHaveTextContent("–");
      full.unmount();
      return [isolated, html];
    };
    const baseline = meters("absent");
    expect(meters(null)).toEqual(baseline);
    expect(meters(makeInitiative())).toEqual(baseline);
    expect(meters(makeInitiative({ total: 0, done: 0 }))).toEqual(baseline);
  });

  it("renders a plan-less pane byte-identically whether the field is absent, null or an empty plan (C6)", () => {
    const html = (over: Partial<SessionDetailView>) => {
      const { container, unmount } = render(pane(makeDetail("a", { stage: stageFacts({ active_pipeline: "alpha" }), ...over })));
      const out = container.innerHTML.replace(/_r_[a-z0-9]+_/g, "_id_");   // React useId differs per mount
      unmount();
      return out;
    };
    const absent = html({});
    expect(html({ initiative: null })).toBe(absent);
    expect(html({ initiative: makeInitiative({ total: 0, done: 0 }) })).toBe(absent);
    expect(absent).not.toMatch(/progressbar|initiative/);
  });

  it("renders a plan-less pane with the REAL End panel open byte-identically, and the panel exactly as alone (Round 4, F11)", () => {
    const end = () => <EndSession name="a" root="/r" preview={null} loading={false} message="" disabled={false}
      onConfirm={() => undefined} onCancel={() => undefined} />;
    const norm = (h: string) => h.replace(/_r_[a-z0-9]+_/g, "_id_");
    const html = (over: Partial<SessionDetailView>) => {
      const { container, unmount } = render(pane(makeDetail("a", { stage: stageFacts({ active_pipeline: "alpha" }), ...over }),
        undefined, { endPanel: end(), endOpen: true }));
      const out = norm(container.innerHTML);
      unmount();
      return out;
    };
    const absent = html({});
    expect(html({ initiative: null })).toBe(absent);
    expect(html({ initiative: makeInitiative({ total: 0, done: 0 }) })).toBe(absent);
    expect(absent).not.toMatch(/progressbar|initiative/);
    const alone = render(end()); const panel = norm(alone.container.innerHTML); alone.unmount();
    expect(absent).toContain(panel);                                   // the End panel itself is unchanged
  });

  it("fits a long title on a small window with the End panel open: one ellipsised title line", () => {
    const long = "A very long initiative title that would never fit on one line of a small Command Center window";
    const { container } = render(pane(makeDetail("a", { initiative: makeInitiative({ title: long }) }), undefined,
      { endPanel: <div className="end-panel-probe">end</div>, endOpen: true }));
    const title = container.querySelector(".initiative-title")!;
    expect(title).toHaveTextContent(long);
    expect(title).toHaveAttribute("title", long);
    expect(container.querySelectorAll(".initiative-strip p")).toHaveLength(2);            // title line + one text line
  });
});
