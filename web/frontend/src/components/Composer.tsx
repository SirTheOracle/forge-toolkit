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
  return (
    <div className="card">
      <h3>Reply to orchestrator</h3>
      <p className="provenance">Pane 0 of {detail.identity.name}</p>
      <textarea
        aria-label="message"
        value={draft}
        onChange={(event) => onDraftChange(event.target.value)}
        placeholder="Free text to the orchestrator. `forge-resume` resumes a paused pipeline."
      />
      <div className="actions">
        <button
          disabled={busy || !mutationsEnabled || !draft.trim() || tooLong}
          onClick={() => onAction("message", { text: draft })}
        >
          Send
        </button>
        <button
          disabled={busy || !mutationsEnabled}
          onClick={() => onDraftChange("forge-resume")}
        >
          Insert forge-resume
        </button>
        <span className={tooLong ? "bad" : "provenance"}>
          {bytes} / {TEXT_MAX_BYTES} bytes
        </span>
      </div>
      <p className="provenance">
        Every browser message goes to pane 0 (the orchestrator) with sender=seat. The draft
        survives the 2 s poll, a session switch, a reload and any error. It is cleared only after
        this exact send is confirmed delivered and you have not edited the draft since.
      </p>
    </div>
  );
}