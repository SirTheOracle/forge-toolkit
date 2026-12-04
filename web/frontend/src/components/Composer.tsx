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
      <h3 className="composer-title">Reply to orchestrator</h3>
      <textarea
        aria-label="message"
        rows={3}
        value={draft}
        onChange={(event) => onDraftChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && canSend) {
            event.preventDefault();
            onAction("message", { text: draft });
          }
        }}
        placeholder={`Write a message to ${detail.identity.name}'s orchestrator`}
      />
      <div className="composer-foot">
        <button
          className="quiet-action"
          disabled={busy || !mutationsEnabled}
          onClick={() => onDraftChange("forge-resume")}
          title="Puts the command forge-resume in the box. Sending it restarts a paused pipeline."
        >
          Insert forge-resume
        </button>
        <span className="provenance">restarts a paused pipeline</span>
        <span className="composer-spacer" />
        {(tooLong || bytes > TEXT_MAX_BYTES * 0.9) && (
          <span className={tooLong ? "bad" : "provenance"}>
            {bytes} / {TEXT_MAX_BYTES} bytes{tooLong ? " — too long to send" : ""}
          </span>
        )}
        <span className="provenance">
          {mutationsEnabled ? "⌘ Enter to send" : "Sending is turned off right now"}
        </span>
        <button className="primary" disabled={!canSend} onClick={() => onAction("message", { text: draft })}>
          Send
        </button>
      </div>
      <details className="composer-help">
        <summary>How sending works</summary>
        <p className="provenance">
          Your message goes to this session's orchestrator (pane 0), the same as typing it there.
          An unsent draft is kept when you switch sessions or reload the page. It is cleared only
          once this exact message is confirmed delivered and you have not edited it since.
        </p>
      </details>
    </div>
  );
}
