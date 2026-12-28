import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import SessionDetail from "../SessionDetail";
import type { Outcome } from "../SessionDetail";
import { AskCards, listsOptions } from "../ActionCards";
import { makeAsk, makeDetail, makeReceipt, orchestrator } from "../../test-fixtures";
import type { SessionDetailView } from "../../types";

vi.mock("../../api", async () => {
  const actual = await vi.importActual<typeof import("../../api")>("../../api");
  return { ...actual, getTranscript: vi.fn().mockResolvedValue({ messages: [], has_older: false, older_cursor: null, coverage: "complete", coverage_note: "", transcript_revision: "r" }) };
});

const ASK = makeAsk("k-1", { ask_id: "ask-1", worker: "claude-opus", stage: "fix-code", slug: "cc-restore",
  question_text: "OK to accept the report and continue?", snippet: "OK to accept the report and continue?" });

/** A stand-in for App: it owns the draft and the explicit ask choice, and the test drives the
 * session's busy flag and latest outcome the way App's intent store would. */
type Drive = { setDetail: (d: SessionDetailView) => void; setOutcome: (o: Outcome | null) => void; setBusy: (b: boolean) => void;
  setChosen: (k: string | undefined) => void; setDraft: (v: string) => void };
function harness(initial: SessionDetailView = makeDetail("a", { asks: [ASK], orchestrator: orchestrator() })) {
  const onSend = vi.fn();
  const drive = {} as Drive;
  let n = 0;
  function Host() {
    const [detail, setDetail] = useState(initial);
    const [outcome, setOutcome] = useState<Outcome | null>(null);
    const [busy, setBusy] = useState(false);
    const [chosen, setChosen] = useState<string | undefined>(undefined);
    const [draft, setDraft] = useState("");
    Object.assign(drive, { setDetail, setOutcome, setBusy, setChosen, setDraft });
    return (
      <SessionDetail detail={detail} mutationsEnabled onAction={vi.fn()} busy={busy}
        onSend={(action, body) => {                                    // App: the intent is pending at once
          onSend(action, body); setDraft(""); setBusy(true); setOutcome({ action, requestId: `r${++n}` });
        }}
        draft={draft} onDraftChange={setDraft} chosenAsk={chosen} onChooseAsk={setChosen}
        outcome={outcome} draftTick={0} receipt={null} problem={null} />
    );
  }
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><Host /></QueryClientProvider>);
  return { onSend, drive };
}
const area = () => screen.getByRole("group", { name: "Answer claude-opus's question" });
const openAndType = (text: string) => {
  fireEvent.click(screen.getByRole("button", { name: "Answer" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Your answer to claude-opus" }), { target: { value: text } });
};

describe("inline answer area (cc-ask-answer-ux)", () => {
  it("open: Answer opens an area on the card naming who gets the answer and what happens next", () => {
    harness();
    expect(screen.getByText("Plain message to the orchestrator")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Answer" }));
    const box = area();
    expect(box).toHaveTextContent("Your answer goes to claude-opus and lets it continue fix-code on cc-restore.");
    expect(box).toHaveTextContent("Free text. Type your answer in your own words.");
    expect(within(box).getByRole("textbox", { name: "Your answer to claude-opus" })).toHaveFocus();
    expect(within(box).getByRole("button", { name: "Send answer" })).toBeDisabled();       // nothing typed yet
    expect(within(box).getByRole("button", { name: "Cancel" })).toBeEnabled();
    // The area lives on the question card, and the bottom reply box steps aside while it is open.
    expect(box.closest(".ask-block")).toHaveClass("answering");
    expect(screen.queryByRole("textbox", { name: "message" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Answer" })).toBeNull();
    expect(screen.getByText("OK to accept the report and continue?", { selector: "pre" })).toBeVisible();
  });

  it("open: Cancel closes the area and returns to a plain message, sending nothing", () => {
    const { onSend } = harness();
    openAndType("draft");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("group", { name: /Answer .*question/ })).toBeNull();
    expect(screen.getByText("Plain message to the orchestrator")).toBeVisible();
    expect(screen.getByRole("textbox", { name: "message" })).toHaveValue("draft");
    expect(onSend).not.toHaveBeenCalled();
  });

  it("sending: Send answer posts answer with the ask handle and shows progress in place", () => {
    const { onSend } = harness();
    openAndType("yes, accept it");
    fireEvent.click(screen.getByRole("button", { name: "Send answer" }));
    expect(onSend).toHaveBeenCalledExactlyOnceWith("answer", { ask_key: "k-1", text: "yes, accept it" });
    expect(within(area()).getByRole("status")).toHaveTextContent("Sending your answer to claude-opus…");
    expect(within(area()).getByRole("button", { name: "Sending answer…" })).toBeDisabled();
    expect(within(area()).getByRole("button", { name: "Cancel" })).toBeDisabled();
  });

  it("sent: a delivered answer says so and stays visible after the question leaves", () => {
    const { drive } = harness();
    openAndType("yes");
    fireEvent.click(screen.getByRole("button", { name: "Send answer" }));
    act(() => {
      drive.setBusy(false);
      drive.setOutcome({ action: "answer", requestId: "r1", receipt: makeReceipt({ action: "answer", request_id: "r1" }) });
      drive.setChosen(undefined);                                   // App drops the choice on delivery
      drive.setDetail(makeDetail("a", { asks: [], orchestrator: orchestrator() }));   // the ask is archived
    });
    const done = screen.getByText("Answer sent to claude-opus").closest(".answer-result")!;
    expect(done).toHaveTextContent("claude-opus has your answer and can continue fix-code on cc-restore.");
    expect(screen.queryByText("Answer delivered")).toBeNull();      // no second, duplicate outcome in the dock
    fireEvent.click(within(done as HTMLElement).getByRole("button", { name: "Close" }));
    expect(screen.queryByText("Answer sent to claude-opus")).toBeNull();
  });

  it("failed: an undelivered answer keeps the area open with the reason and a retry", () => {
    const { drive } = harness();
    openAndType("yes");
    fireEvent.click(screen.getByRole("button", { name: "Send answer" }));
    act(() => {
      drive.setBusy(false);
      drive.setOutcome({ action: "answer", requestId: "r1", receipt: makeReceipt({ action: "answer", request_id: "r1",
        summary: "Pane 1 did not accept the text.", components: { ...makeReceipt().components, delivered: false } }) });
      drive.setDraft("yes");                                        // App puts the failed text back
    });
    const alert = within(area()).getByRole("alert");
    expect(alert).toHaveTextContent("Your answer was not delivered.");
    expect(alert).toHaveTextContent("Pane 1 did not accept the text.");
    expect(within(area()).getByRole("textbox", { name: "Your answer to claude-opus" })).toHaveValue("yes");
    expect(within(area()).getByRole("button", { name: "Send answer again" })).toBeEnabled();
  });

  it("failed: a refused request shows the server's reason", () => {
    const { drive } = harness();
    openAndType("yes");
    fireEvent.click(screen.getByRole("button", { name: "Send answer" }));
    act(() => { drive.setBusy(false); drive.setOutcome({ action: "answer", requestId: "r1", error: "Sending is disabled on this server." }); drive.setDraft("yes"); });
    expect(within(area()).getByRole("alert")).toHaveTextContent("Sending is disabled on this server.");
  });

  it("sent: a delivered retry is not relabelled closed when its question is archived afterwards", () => {
    const { onSend, drive } = harness();
    openAndType("yes");
    fireEvent.click(screen.getByRole("button", { name: "Send answer" }));
    act(() => { drive.setBusy(false); drive.setOutcome({ action: "answer", requestId: "r1", error: "Pane busy." }); drive.setDraft("yes"); });
    fireEvent.click(screen.getByRole("button", { name: "Send answer again" }));
    expect(onSend).toHaveBeenCalledTimes(2);
    act(() => {
      drive.setBusy(false);
      drive.setOutcome({ action: "answer", requestId: "r2", receipt: makeReceipt({ action: "answer", request_id: "r2" }) });
    });                                                             // App keeps its stale choice here
    expect(screen.getByText("Answer sent to claude-opus")).toBeVisible();
    expect(screen.queryByRole("group", { name: /Answer .*question/ })).toBeNull();   // the area does not reopen
    act(() => { drive.setDetail(makeDetail("a", { asks: [], orchestrator: orchestrator() })); });
    expect(screen.getByText("Answer sent to claude-opus")).toBeVisible();
    expect(screen.queryByText("This question is closed")).toBeNull();
    expect(screen.queryByText(/no longer open/)).toBeNull();
  });

  it("closed: a question that closes while the area is open says so and sends nothing", () => {
    const { onSend, drive } = harness();
    openAndType("keep this");
    act(() => { drive.setDetail(makeDetail("a", { asks: [], orchestrator: orchestrator() })); });
    const closed = screen.getByText("This question is closed").closest(".answer-result")!;
    expect(closed).toHaveTextContent("claude-opus no longer needs an answer to ask-1, so nothing was sent.");
    expect(closed).toHaveTextContent("Your text is kept in the reply box below as a plain message to the orchestrator.");
    expect(screen.queryByRole("button", { name: /Send answer/ })).toBeNull();
    expect(screen.getByRole("textbox", { name: "message" })).toHaveValue("keep this");
    expect(screen.getByText("Plain message to the orchestrator")).toBeVisible();
    expect(onSend).not.toHaveBeenCalled();
  });

  it("closed: a closed (not actionable) ask renders with no Answer button", () => {
    render(<AskCards asks={[{ ...ASK, actionable: false, ownership_note: "" }]} onAnswer={vi.fn()} onDismiss={vi.fn()}
      busy={false} mutationsEnabled />);
    expect(screen.queryByRole("button", { name: "Answer" })).toBeNull();
    expect(screen.getByText("This question is closed and cannot be answered.")).toBeInTheDocument();
  });

  it("says when the question lists options", () => {
    expect(listsOptions({ question_text: "Pick one:\n1. keep\n2. drop", snippet: "" })).toBe(true);
    expect(listsOptions({ question_text: "OK to continue?", snippet: "" })).toBe(false);
    harness(makeDetail("a", { asks: [{ ...ASK, question_text: "Pick one:\n1. keep\n2. drop" }], orchestrator: orchestrator() }));
    fireEvent.click(screen.getByRole("button", { name: "Answer" }));
    expect(area()).toHaveTextContent("The question lists options. Type the one you pick, or write your own answer.");
  });
});
