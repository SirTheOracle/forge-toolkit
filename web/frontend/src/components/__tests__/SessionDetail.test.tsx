import { render, screen, fireEvent } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import SessionDetail, { ContextMeters } from "../SessionDetail";
import { makeDetail, orchestrator } from "../../test-fixtures";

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
    fireEvent.click(screen.getByRole("button", { name: "Clear context" }));
    expect(onAction).not.toHaveBeenCalled();
    expect(screen.getByText("The orchestrator will forget this conversation.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear it" }));
    expect(onAction).toHaveBeenCalledWith("clear", { control: "clear" });
    expect(screen.getByRole("button", { name: "Clear context" })).toBeInTheDocument();
  });

  it("sends nothing when the owner keeps the context", () => {
    const onAction = mount();
    fireEvent.click(screen.getByRole("button", { name: "Clear context" }));
    fireEvent.click(screen.getByRole("button", { name: "Keep it" }));
    expect(onAction).not.toHaveBeenCalled();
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
});
