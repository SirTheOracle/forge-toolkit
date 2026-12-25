import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import ActionCards, { deliveryLabel, AskCards, ReadOnlyAsks } from "../ActionCards";
import type { AckScope, BoardItem, OperationReceipt, SessionDetailView } from "../../types";

/** Open asks render as blocks (OpenItems); the rest fold away in Details. */
function Asks({ detail, onAction = vi.fn(), busy = false, mutationsEnabled = true }: {
  detail: SessionDetailView; onAction?: Parameters<typeof AskCards>[0]["onDismiss"];
  busy?: boolean; mutationsEnabled?: boolean;
}) {
  return <><AskCards asks={detail.asks.filter((ask) => ask.actionable)} onDismiss={onAction}
    onAnswer={vi.fn()} busy={busy} mutationsEnabled={mutationsEnabled} />
    <ReadOnlyAsks detail={detail} onAction={onAction} busy={busy} mutationsEnabled={mutationsEnabled} /></>;
}
const showAsks = (detail: Partial<SessionDetailView>) =>
  render(<Asks detail={{ ...base, ...detail } as SessionDetailView} />);

const base = {
  revision: 1, generated_at: "t",
  identity: { key: "s-1", name: "forge-x", root: "/p/a", session_id: "$4",
              created: "1700000000", label: "a", label_source: "root_basename",
              repo_alias: null, repo_id: null, has_dev: true },
  objective_excerpt: null, objective_source: null,
  stage: { session_pending_stage: null, session_pending_source: "", current_pending: null,
           concurrent_pending: [], parked: [], running: false, running_evidence: "",
           active_pipeline: null, last_stage_completed: null, last_stage_status: null,
           last_worker: null, next_stage_intent: null, context_updated_at: null,
           board_stages: [], ambiguous: false, ambiguity_detail: "", status_excerpt: null },
  asks: [], board_items: [], feed: [], feed_backlog: false, feed_backlog_detail: "",
  responses: [], sources: [], callbacks: [], ack_scope: null,
} as unknown as SessionDetailView;

const scope: AckScope = {
  target: "forge-x", target_kind: "session",
  visible: [{ condition: "NEEDS-ASK", msg: "asked", root: "/p/a", session: "forge-x",
              slug: "s1", acked: false, in_fleet: true }],
  outside_fleet_count: 3,
  estimate_note: "Estimate only: ack rescans at ack time, so the applied count can be higher "
    + "or lower than this preview.",
  available: true, unavailable_reason: "",
};

function show(detail: Partial<SessionDetailView>, receipt: OperationReceipt | null = null) {
  return render(
    <ActionCards detail={{ ...base, ...detail } as SessionDetailView} mutationsEnabled
                 onAction={vi.fn()} busy={false} receipt={receipt} problem={null} />,
  );
}

describe("ack", () => {
  it("advertises the scope and the outside-fleet aggregate", () => {
    show({ ack_scope: scope });
    expect(screen.getByText(/NEEDS-ASK — asked/)).toBeInTheDocument();
    expect(screen.getByText(/3 matching condition\(s\) outside this fleet/)).toBeInTheDocument();
  });

  it("never says 'up to N' — the estimate runs in BOTH directions", () => {
    const { container } = show({ ack_scope: scope });
    expect(screen.getByText(/higher or lower/)).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/up to \d/);
  });

  it("is disabled with a reason when no scope is available", () => {
    show({ ack_scope: { ...scope, available: false,
                        unavailable_reason: "state.lock held by another run" } });
    expect(screen.getByText(/Ack is disabled/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Acknowledge/ })).toBeNull();
  });
});

describe("asks", () => {
  const ask = {
    object_key: "o-" + "a".repeat(32), ask_id: "ask-1", mode: "stage",
    emitted_at: "2026-09-14T10:00:00Z", slug: "s", stage: "coding", worker: "codex-a",
    snippet: "Which option?", question_text: "Which option?\n1. a\n2. b",
    text_state: "full" as const, text_label: "Saved question", saved_bytes: 20,
    full_redacted_bytes: 20, actionable: true, ownership_note: "",
  };

  it("shows an actionable ask with compact actions and no answer textbox", () => {
    showAsks({ asks: [ask] });
    expect(screen.getByText("Question from codex-a")).toBeInTheDocument();
    expect(screen.queryByLabelText("answer ask-1")).toBeNull();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.getByRole("button", { name: "Answer" })).toBeInTheDocument();
  });

  it("shows a wrong-session ask as evidence with no answer control", () => {
    showAsks({ asks: [{ ...ask, actionable: false,
                    ownership_note: "This ask belongs to session 'forge-y', not 'forge-x'." }] });
    expect(screen.getByText(/belongs to session 'forge-y'/)).toBeInTheDocument();
    expect(screen.queryByLabelText("answer ask-1")).toBeNull();
  });

  it("folds asks that cannot be answered here into one collapsed group, below the open ones", () => {
    const { container } = showAsks({ asks: [
      { ...ask, object_key: "o-" + "b".repeat(32), ask_id: "ask-2", actionable: false, ownership_note: "No session." },
      ask,
      { ...ask, object_key: "o-" + "c".repeat(32), ask_id: "ask-3", actionable: false, ownership_note: "No session." },
    ] });
    const group = container.querySelector("details.older-asks")!;
    expect(group).not.toBeNull();
    expect(group.hasAttribute("open")).toBe(false);
    expect(screen.getByText("2 other asks that cannot be answered from this page")).toBeInTheDocument();
    expect(group.textContent).toContain("ask-2");
    expect(group.textContent).toContain("ask-3");
    expect(group.textContent).not.toContain("ask-1");
    expect(screen.getAllByText(/Ask ask-1/)).toHaveLength(1);
  });

  it("labels a truncated question and never implies the remainder exists", () => {
    showAsks({ asks: [{ ...ask, text_state: "truncated" as const,
                    text_label: "Saved question truncated (65536 of 90000 redacted bytes saved)" }] });
    expect(screen.getByText(/Saved question truncated/)).toBeInTheDocument();
    expect(screen.getByText(/never retained and is not/)).toBeInTheDocument();
  });
});

describe("ask actions", () => {
  const ask = { object_key: "o-" + "d".repeat(32), ask_id: "ask-dismiss", mode: "stage",
    emitted_at: "2026-09-14T10:00:00Z", slug: "s", stage: "coding", worker: "codex-a",
    snippet: "Which option?", question_text: "Which option?\n1. a", text_state: "full" as const,
    text_label: "Saved question", saved_bytes: 10, full_redacted_bytes: 10,
    actionable: true, ownership_note: "" };

  it("posts dismiss with the server ask handle and starts collapsed", () => {
    const onAction = vi.fn();
    const { container } = render(<Asks detail={{ ...base, asks: [ask] } as SessionDetailView} onAction={onAction} />);
    expect(container.querySelector("details")!.hasAttribute("open")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(onAction).toHaveBeenCalledWith("dismiss", { ask_key: ask.object_key });
  });

  it("disables dismiss while busy or mutations are disabled", () => {
    const { rerender } = render(<Asks detail={{ ...base, asks: [ask] } as SessionDetailView} busy />);
    expect(screen.getByRole("button", { name: "Dismiss" })).toBeDisabled();
    rerender(<Asks detail={{ ...base, asks: [ask] } as SessionDetailView} mutationsEnabled={false} />);
    expect(screen.getByRole("button", { name: "Dismiss" })).toBeDisabled();
  });
});

describe("session controls", () => {
  it("renders no ask or terminal-required controls, and no Pause or Stop button", () => {
    const ask = { object_key: "o-" + "a".repeat(32), ask_id: "ask-1", mode: "stage", emitted_at: "t", slug: "s",
      stage: "coding", worker: null, snippet: "q", question_text: "q", text_state: "full" as const, text_label: "l",
      saved_bytes: 1, full_redacted_bytes: 1, actionable: true, ownership_note: "" };
    // Typed so the file's `BoardItem` import stays used once the terminal-required block is deleted
    // (tsconfig noUnusedLocals: true would otherwise fail `tsc --noEmit`).
    const row: BoardItem = { condition: "NEEDS-PERMISSION", row_class: "hot", state: null, msg: "m",
      slug: null, stage: null, acked: false, session: "forge-x", root: "/p/a", label: "a" };
    show({ asks: [ask], board_items: [row] });
    expect(screen.queryByLabelText("answer ask-1")).toBeNull();
    expect(screen.queryByText("Terminal required")).toBeNull();
    expect(screen.queryByRole("button", { name: "Pause" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
    // The Control card now says what Pause pipeline / Stop pipeline leave open, and where End is.
    expect(screen.getByText(/Neither closes tmux/)).toBeInTheDocument();
  });

  it("offers Insert forge-resume and the sending help in the Control card", () => {
    const onInsertResume = vi.fn();
    render(<ActionCards detail={base} mutationsEnabled onAction={vi.fn()} busy={false} receipt={null} problem={null}
      onInsertResume={onInsertResume} />);
    fireEvent.click(screen.getByRole("button", { name: /Insert forge-resume/ }));
    expect(onInsertResume).toHaveBeenCalled();
    expect(screen.getByText("How sending works")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Resume$/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Skip/i })).toBeNull();
  });
});

describe("receipts", () => {
  function receipt(overrides: Partial<OperationReceipt>): OperationReceipt {
    return {
      operation_id: "i:1", server_instance: "i",
      request_id: "11111111-1111-4111-a111-111111111111", session_key: "s-1",
      action: "answer", state: "exited", duplicate: false, created_at: "t",
      finished_at: "t", rc: 0, summary: "", stdout: "", stderr: "", truncated_output: false,
      components: { recorded: null, delivered: null, cleanup: null, lock_release_state: null,
                    finalize: null, park_result: null, spawn_result: null, ack_outcome: null,
                    ack_applied_count: null, offers_redispatch: false },
      uncertainty: "",
      ...overrides,
    };
  }

  const dispatch = "dispatch_id=cc-20261222T181207Z-8daf44 mode=inline";
  const cleanup = "forge: answer-cleanup ask=ask-1 slug=alpha stage=coding outcome=consumed rc=0 capture=ok";
  const success = receipt({ stderr: `${cleanup}\n${dispatch}\n`,
    components: { ...receipt({}).components, delivered: true, cleanup: "consumed" } });

  it("recognizes a routine answer and its proven cleanup diagnostic", () => {
    expect(deliveryLabel(success)).toBe("Answer delivered");
  });

  it.each([
    { stderr: `${cleanup}\n${dispatch}\nforge: warning: delivery needs attention` },
    { stderr: `${cleanup}\n${dispatch} unexpected bytes` },
    { stderr: `${cleanup.replace("capture=ok", "capture=unavailable")}\n${dispatch}` },
    { stderr: `${dispatch}\n${cleanup}` },
    { stderr: `${cleanup}\n${cleanup}\n${dispatch}` },
    { action: "answer-terminal", stderr: dispatch },
    { duplicate: true },
    { components: { ...success.components, refusal_code: "refused" } },
    { components: { ...success.components, finalize: "deferred" as const } },
    { components: { ...success.components, cleanup: "noop" as const } },
  ])("keeps exceptional or non-message delivery on a full card (%o)", (over) => {
    expect(deliveryLabel({ ...success, ...over })).toBeNull();
  });

  it("shows delivered and cleanup as separate components", () => {
    show({}, receipt({
      summary: "Answer delivered; callback cleanup FAILED.",
      components: { ...receipt({}).components, delivered: true, cleanup: "failed" },
    }));
    expect(screen.getByText("Delivered")).toBeInTheDocument();
    expect(screen.getByText("failed")).toBeInTheDocument();
    expect(screen.queryByText(/Re-deliver with a PLAIN message/)).toBeNull();
  });

  it("offers a plain redispatch ONLY on a delivery failure", () => {
    show({}, receipt({
      components: { ...receipt({}).components, delivered: false, offers_redispatch: true },
    }));
    expect(screen.getByText(/Re-deliver with a PLAIN message/)).toBeInTheDocument();
  });

  it("surfaces restart uncertainty rather than a success or failure verdict", () => {
    show({}, receipt({ state: "unknown", uncertainty: "The server restarted." }));
    expect(screen.getByText("The server restarted.")).toBeInTheDocument();
  });

  it("says a duplicate request launched nothing twice", () => {
    show({}, receipt({ duplicate: true }));
    expect(screen.getByText(/nothing was launched twice/)).toBeInTheDocument();
  });
});