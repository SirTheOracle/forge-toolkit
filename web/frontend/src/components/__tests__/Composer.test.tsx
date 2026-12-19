import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import Composer from "../Composer";
import type { SessionDetailView } from "../../types";
import type { ReplyTarget } from "../../session";
import { makeAsk } from "../../test-fixtures";

const detail = {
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

function harness(draft: string, onDraftChange = vi.fn(), onAction = vi.fn(), busy = false) {
  return render(
    <Composer detail={detail} mutationsEnabled draft={draft}
              onDraftChange={onDraftChange} onAction={onAction} busy={busy} />,
  );
}

describe("composer", () => {
  it("keeps the draft across a re-render, which is what a 2 s poll is", () => {
    const { rerender } = harness("half typed");
    expect(screen.getByLabelText("message")).toHaveValue("half typed");
    rerender(
      <Composer detail={{ ...detail, revision: 2 }} mutationsEnabled draft="half typed"
                onDraftChange={vi.fn()} onAction={vi.fn()} busy={false} />,
    );
    expect(screen.getByLabelText("message")).toHaveValue("half typed");
  });

  it("sends the draft and does not clear it itself", async () => {
    const onAction = vi.fn();
    const onDraftChange = vi.fn();
    harness("hello", onDraftChange, onAction);
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onAction).toHaveBeenCalledWith("message", { text: "hello" });
    expect(onDraftChange).not.toHaveBeenCalled();
  });

  it("refuses to send past the 64 KiB byte limit, counting UTF-8 not characters", () => {
    harness("é".repeat(33000));                        // 66000 bytes, 33000 characters
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    expect(screen.getByText(/66000 \/ 65536 bytes/)).toBeInTheDocument();
  });

  it("disables sending in read-only mode", () => {
    render(
      <Composer detail={detail} mutationsEnabled={false} draft="hi"
                onDraftChange={vi.fn()} onAction={vi.fn()} busy={false} />,
    );
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  });

  it("labels the button from its prop", () => {
    render(<Composer detail={detail} mutationsEnabled draft="hi" onDraftChange={vi.fn()} onAction={vi.fn()} busy={false} sendLabel="Send and next" />);
    expect(screen.getByRole("button", { name: "Send and next" })).toBeEnabled();
  });

  it("sends with Cmd+Enter or Ctrl+Enter, the same as the button", () => {
    const onAction = vi.fn();
    harness("hello", vi.fn(), onAction);
    fireEvent.keyDown(screen.getByLabelText("message"), { key: "Enter", metaKey: true });
    fireEvent.keyDown(screen.getByLabelText("message"), { key: "Enter", ctrlKey: true });
    expect(onAction).toHaveBeenCalledTimes(2);
    expect(onAction).toHaveBeenCalledWith("message", { text: "hello" });
  });

  it("has no target line when no ask is open", () => {
    harness("hi");
    expect(screen.getByText("Plain message to the orchestrator")).toBeVisible();
  });
});

describe("composer: Enter to send (chat-typical)", () => {
  it("Enter sends when a send is allowed", () => {
    const onAction = vi.fn();
    harness("hello", vi.fn(), onAction);
    fireEvent.keyDown(screen.getByLabelText("message"), { key: "Enter" });
    expect(onAction).toHaveBeenCalledWith("message", { text: "hello" });
  });

  it("Shift+Enter does not send (it adds a line)", () => {
    const onAction = vi.fn();
    harness("hello", vi.fn(), onAction);
    fireEvent.keyDown(screen.getByLabelText("message"), { key: "Enter", shiftKey: true });
    expect(onAction).not.toHaveBeenCalled();
  });

  it("Enter during IME composition does not send", () => {
    const onAction = vi.fn();
    harness("hello", vi.fn(), onAction);
    fireEvent.keyDown(screen.getByLabelText("message"), { key: "Enter", isComposing: true });
    expect(onAction).not.toHaveBeenCalled();
  });

  it("Enter at keyCode 229 (an alternate IME signal) does not send", () => {
    const onAction = vi.fn();
    harness("hello", vi.fn(), onAction);
    fireEvent.keyDown(screen.getByLabelText("message"), { key: "Enter", keyCode: 229 });
    expect(onAction).not.toHaveBeenCalled();
  });

  it("Enter with an empty or whitespace-only box does nothing", () => {
    const onAction = vi.fn();
    harness("   ", vi.fn(), onAction);
    fireEvent.keyDown(screen.getByLabelText("message"), { key: "Enter" });
    expect(onAction).not.toHaveBeenCalled();
  });

  it("Enter while busy (a send already in flight) does not send again", () => {
    const onAction = vi.fn();
    harness("hello", vi.fn(), onAction, true);
    fireEvent.keyDown(screen.getByLabelText("message"), { key: "Enter" });
    expect(onAction).not.toHaveBeenCalled();
  });

  it("Enter while sending is disabled does not send", () => {
    const onAction = vi.fn();
    render(
      <Composer detail={detail} mutationsEnabled={false} draft="hello"
                onDraftChange={vi.fn()} onAction={onAction} busy={false} />,
    );
    fireEvent.keyDown(screen.getByLabelText("message"), { key: "Enter" });
    expect(onAction).not.toHaveBeenCalled();
  });

  it("names Enter and Shift+Enter in the hint, with no Cmd+Return wording", () => {
    harness("hi");
    expect(screen.getByText("Enter sends · Shift+Enter adds a line")).toBeInTheDocument();
    expect(screen.queryByText(/Cmd/)).toBeNull();
    expect(screen.queryByText(/Command.?Return/)).toBeNull();
  });
});

describe("composer: auto-grow height", () => {
  it("follows scrollHeight up to a cap, then scrolls inside instead of growing further", () => {
    const scrollHeight = vi.spyOn(HTMLTextAreaElement.prototype, "scrollHeight", "get");
    scrollHeight.mockReturnValue(80);
    const { rerender } = harness("one line");
    const ta = screen.getByLabelText("message") as HTMLTextAreaElement;
    expect(ta.style.height).toBe("80px");
    expect(ta.style.overflowY).toBe("hidden");

    scrollHeight.mockReturnValue(5000); // far past the ~12-line / 40vh cap
    rerender(
      <Composer detail={detail} mutationsEnabled draft={"line\n".repeat(60)}
                onDraftChange={vi.fn()} onAction={vi.fn()} busy={false} />,
    );
    const capped = parseFloat(ta.style.height);
    expect(capped).toBeLessThan(5000);
    expect(capped).toBeLessThanOrEqual(Math.min(12 * 21, window.innerHeight * 0.4));
    expect(ta.style.overflowY).toBe("auto");
  });

  it("shrinks back down when the draft is cleared, e.g. after a successful send", () => {
    const scrollHeight = vi.spyOn(HTMLTextAreaElement.prototype, "scrollHeight", "get");
    scrollHeight.mockReturnValue(120);
    const { rerender } = harness("several\nlines\nof\ntext");
    const ta = screen.getByLabelText("message") as HTMLTextAreaElement;
    expect(ta.style.height).toBe("120px");

    scrollHeight.mockReturnValue(29); // back to roughly one line
    rerender(
      <Composer detail={detail} mutationsEnabled draft=""
                onDraftChange={vi.fn()} onAction={vi.fn()} busy={false} />,
    );
    expect(ta.style.height).toBe("29px");
  });
});

describe("reply target (C13)", () => {
  const withAsk = { ...detail, asks: [makeAsk("k1", { ask_id: "ask-1", worker: "codex-a" })] } as SessionDetailView;
  const asked: ReplyTarget = { kind: "ask", askKey: "k1", askId: "ask-1", worker: "codex-a" };
  function show(target: ReplyTarget, d = withAsk, onAction = vi.fn(), onChoose = vi.fn(), notice = false) {
    render(<Composer detail={d} mutationsEnabled draft="take path A" onDraftChange={vi.fn()} onAction={onAction}
      busy={false} target={target} onChoose={onChoose} notice={notice} />);
    return { onAction, onChoose };
  }

  it("defaults to a plain message with an ask open, and Send posts message", () => {
    const { onAction } = show({ kind: "message" });
    expect(screen.getByText(/Plain message/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onAction).toHaveBeenCalledWith("message", { text: "take path A" });
  });

  it("offers Answer {ask_id} instead, which chooses that ask", () => {
    const { onChoose } = show({ kind: "message" });
    fireEvent.click(screen.getByRole("button", { name: "Answer ask-1 instead" }));
    expect(onChoose).toHaveBeenCalledWith("k1");
  });

  it("with an ask chosen, says so in the warning style and Send posts answer with the ask key", () => {
    const { onAction, onChoose } = show(asked);
    expect(screen.getByText(/Answering ask-1 from codex-a/)).toHaveClass("target-ask");
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onAction).toHaveBeenCalledWith("answer", { ask_key: "k1", text: "take path A" });
    fireEvent.click(screen.getByRole("button", { name: "Send as a plain message instead" }));
    expect(onChoose).toHaveBeenCalledWith(undefined);
  });

  it("offers a select when several asks are open", () => {
    const several = { ...detail, asks: [makeAsk("k1", { ask_id: "ask-1" }), makeAsk("k2", { ask_id: "ask-2", worker: "codex-b" })] } as SessionDetailView;
    const { onChoose } = show({ kind: "message" }, several);
    fireEvent.change(screen.getByLabelText("Answer a question instead"), { target: { value: "k2" } });
    expect(onChoose).toHaveBeenCalledWith("k2");
    expect(screen.getByRole("option", { name: "ask-2 · codex-b" })).toBeInTheDocument();
  });

  it("says when the chosen question is no longer open", () => {
    show({ kind: "message" }, detail, vi.fn(), vi.fn(), true);
    expect(screen.getByText("That question is no longer open. This will be sent as a plain message.")).toBeInTheDocument();
  });
});