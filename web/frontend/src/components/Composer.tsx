import type { Ref } from "react";
import type { ActionBody } from "../api";
import type { SessionDetailView } from "../types";
import type { ReplyTarget } from "../session";
import { actionableAsks } from "../session";

const TEXT_MAX_BYTES = 64 * 1024;

interface Props {
  detail: SessionDetailView;
  mutationsEnabled: boolean;
  draft: string;
  onDraftChange: (value: string) => void;
  onAction: (action: string, body: Omit<ActionBody, "request_id" | "revision">) => void;
  busy: boolean;
  /** "Send and next" or "Send" (plan §3.6). */
  sendLabel?: string;
  target?: ReplyTarget;
  /** Choose an ask to answer (its object_key), or undefined for a plain message. */
  onChoose?: (askKey: string | undefined) => void;
  /** Rule 6: the chosen question is no longer open. Shown until the next edit or send. */
  notice?: boolean;
  onDismissNotice?: () => void;
  inputRef?: Ref<HTMLTextAreaElement>;
}

/** The reply box (plan §3.5): one textarea, one primary button, and a target line only when the
 * session has an actionable ask. The default target is always a plain message (C13). */
export default function Composer({
  detail, mutationsEnabled, draft, onDraftChange, onAction, busy, sendLabel = "Send",
  target = { kind: "message" }, onChoose, notice = false, onDismissNotice, inputRef,
}: Props) {
  const bytes = new TextEncoder().encode(draft).length;
  const tooLong = bytes > TEXT_MAX_BYTES;
  const canSend = !busy && mutationsEnabled && Boolean(draft.trim()) && !tooLong;
  const asks = actionableAsks(detail);
  const send = () => {
    onDismissNotice?.();
    if (target.kind === "ask") onAction("answer", { ask_key: target.askKey, text: draft });
    else onAction("message", { text: draft });
  };
  return (
    <div className="composer">
      {asks.length > 0 && (
        target.kind === "ask" ? (
          <p className="target-line target-ask">
            Answering {target.askId} from {target.worker ?? "a worker"}{" "}
            <button className="text-button" onClick={() => onChoose?.(undefined)}>Send as a plain message instead</button>
          </p>
        ) : (
          <p className="target-line">
            Plain message{" "}
            {asks.length === 1 ? (
              <button className="text-button" onClick={() => onChoose?.(asks[0]!.object_key)}>Answer {asks[0]!.ask_id} instead</button>
            ) : (
              <select aria-label="Answer a question instead" value="" onChange={(e) => { if (e.target.value) onChoose?.(e.target.value); }}>
                <option value="">Answer a question instead</option>
                {asks.map((ask) => (
                  <option key={ask.object_key} value={ask.object_key}>{ask.ask_id} · {ask.worker ?? "a worker"}</option>
                ))}
              </select>
            )}
          </p>
        )
      )}
      {notice && <p className="target-line target-ask" role="status">That question is no longer open. This will be sent as a plain message.</p>}
      <div className="composer-box">
        <textarea
          ref={inputRef}
          aria-label="message"
          rows={2}
          value={draft}
          onChange={(event) => { onDismissNotice?.(); onDraftChange(event.target.value); }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && canSend) {
              event.preventDefault();
              send();
            }
          }}
          placeholder="Reply to the orchestrator"
        />
        <button className="primary" disabled={!canSend} onClick={send}>{sendLabel}</button>
      </div>
      {(tooLong || bytes > TEXT_MAX_BYTES * 0.9) && (
        <p className={tooLong ? "composer-note bad" : "composer-note"}>
          {bytes} / {TEXT_MAX_BYTES} bytes{tooLong ? " — too long to send" : ""}
        </p>
      )}
      {!mutationsEnabled && <p className="composer-note">Sending is turned off right now</p>}
    </div>
  );
}
