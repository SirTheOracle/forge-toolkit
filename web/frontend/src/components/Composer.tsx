import type { ActionBody } from "../api";
import type { SessionDetailView } from "../types";

const TEXT_MAX_BYTES = 64 * 1024;

interface Props {
  detail: SessionDetailView;
  mutationsEnabled: boolean;
  draft: string;
  onDraftChange: (value: string) => void;
  onAction: (action: string, body: Omit<ActionBody, "request_id" | "revision">) => void;
  busy: boolean;
}

export default function Composer({
  detail,
  mutationsEnabled,
  draft,
  onDraftChange,
  onAction,
  busy,
}: Props) {
  const bytes = new TextEncoder().encode(draft).length;
  const tooLong = bytes > TEXT_MAX_BYTES;
  const canSend = !busy && mutationsEnabled && Boolean(draft.trim()) && !tooLong;
  return (
    <div className="composer">
      <div className="composer-label">
        <h3>Reply to orchestrator</h3>
        <span className="provenance">Pane 0 of {detail.identity.name}</span>
      </div>
      <div className="composer-row">
        <textarea
          aria-label="message"
          value={draft}
          onChange={(event) => onDraftChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && canSend) {
              event.preventDefault();
              onAction("message", { text: draft });
            }
          }}
          placeholder="Write a message to the orchestrator"
        />
        <div className="actions composer-actions">
          <button
            className="primary"
            disabled={!canSend}
            onClick={() => onAction("message", { text: draft })}
          >
            Send
          </button>
          <button
            disabled={busy || !mutationsEnabled}
            onClick={() => onDraftChange("forge-resume")}
            title="Fills the box with forge-resume, which resumes a paused pipeline"
          >
            Insert forge-resume
          </button>
        </div>
      </div>
      <div className="composer-foot">
        <span className="provenance">
          {mutationsEnabled ? "Send with ⌘ Enter or Ctrl Enter." : "Sending is turned off right now."}
        </span>
        <span className={tooLong ? "bad" : "provenance"}>
          {bytes} / {TEXT_MAX_BYTES} bytes
        </span>
      </div>
      <details className="composer-help">
        <summary>How sending works</summary>
        <p className="provenance">
          Every browser message goes to pane 0 (the orchestrator) with sender=seat. The draft
          survives the 2 s poll, a session switch, a reload and any error. It is cleared only after
          this exact send is confirmed delivered and you have not edited the draft since.
        </p>
      </details>
    </div>
  );
}
