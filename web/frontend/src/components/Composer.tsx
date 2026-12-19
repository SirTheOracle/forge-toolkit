import { useLayoutEffect, useRef } from "react";
import type { ReactNode, Ref } from "react";
import type { ActionBody } from "../api";
import type { SessionDetailView } from "../types";
import type { ReplyTarget } from "../session";
import { actionableAsks } from "../session";

const TEXT_MAX_BYTES = 64 * 1024;

/** Auto-grow tuning: start at one line, grow with the content, and stop at whichever cap is
 * smaller — about 12 lines, or 40% of the viewport — then scroll inside instead of growing
 * further (so the box never eats the whole page on a long paste). */
const MAX_LINES = 12;
const PX_PER_LINE = 21; // the composer's fs-14 text at a 1.46 line-height, rounded
const MAX_VIEWPORT_FRACTION = 0.4;

function autosize(el: HTMLTextAreaElement) {
  el.style.height = "auto";
  const cap = Math.min(MAX_LINES * PX_PER_LINE, window.innerHeight * MAX_VIEWPORT_FRACTION);
  const next = Math.min(el.scrollHeight, cap);
  el.style.height = `${next}px`;
  el.style.overflowY = el.scrollHeight > cap ? "auto" : "hidden";
}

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
  /** The visible worker tray already supplies the single ask's Answer button. */
  workerTrayVisible?: boolean;
  delivery?: ReactNode;
}

/** The editor always identifies its recipient. Only an explicit ask choice changes routing. */
export default function Composer({
  detail, mutationsEnabled, draft, onDraftChange, onAction, busy, sendLabel = "Send",
  target = { kind: "message" }, onChoose, notice = false, onDismissNotice, inputRef, workerTrayVisible = false, delivery,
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

  const taRef = useRef<HTMLTextAreaElement | null>(null);
  const boxRef = useRef<HTMLDivElement | null>(null);
  const setTextareaRef = (el: HTMLTextAreaElement | null) => {
    taRef.current = el;
    if (typeof inputRef === "function") inputRef(el);
    else if (inputRef) (inputRef as { current: HTMLTextAreaElement | null }).current = el;
  };
  useLayoutEffect(() => {
    if (taRef.current) autosize(taRef.current);
  }, [draft]);
  useLayoutEffect(() => {
    const onResize = () => { if (taRef.current) autosize(taRef.current); };
    window.addEventListener("resize", onResize);
    let width = boxRef.current?.clientWidth;
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(([entry]) => {
      const next = entry?.target.clientWidth;
      if (width === next) return;
      width = next;
      onResize();
    });
    if (boxRef.current) observer?.observe(boxRef.current);
    return () => { window.removeEventListener("resize", onResize); observer?.disconnect(); };
  }, []);
  return (
    <div className="composer">
      {target.kind === "ask" ? (
        <p className="target-line target-ask">
          Answering {target.askId} from {target.worker ?? "a worker"}{" "}
          <button className="text-button" onClick={() => onChoose?.(undefined)}>Send as a plain message instead</button>
        </p>
      ) : (
        <p className="target-line">
          Plain message to the orchestrator{" "}
          {asks.length === 1 && !workerTrayVisible && (
            <button className="text-button" onClick={() => onChoose?.(asks[0]!.object_key)}>Answer {asks[0]!.ask_id} instead</button>
          )}
          {asks.length > 1 && (
            <select aria-label="Answer a question instead" value="" onChange={(e) => { if (e.target.value) onChoose?.(e.target.value); }}>
              <option value="">Answer a question instead</option>
              {asks.map((ask) => (
                <option key={ask.object_key} value={ask.object_key}>{ask.ask_id} · {ask.worker ?? "a worker"}</option>
              ))}
            </select>
          )}
        </p>
      )}
      {notice && <p className="target-line target-ask" role="status">That question is no longer open. This will be sent as a plain message.</p>}
      <div className="composer-box" ref={boxRef}>
        <textarea
          ref={setTextareaRef}
          aria-label="message"
          rows={1}
          value={draft}
          onChange={(event) => { onDismissNotice?.(); onDraftChange(event.target.value); }}
          onKeyDown={(event) => {
            if (event.key !== "Enter") return;
            if (event.nativeEvent.isComposing || event.keyCode === 229) return;
            if (event.metaKey || event.ctrlKey) {
              if (canSend) { event.preventDefault(); send(); }
              return;
            }
            if (event.shiftKey) return;
            event.preventDefault();
            if (canSend) send();
          }}
          placeholder="Reply to the orchestrator"
        />
        <button className="primary" disabled={!canSend} onClick={send}>{sendLabel}</button>
      </div>
      <div className="composer-meta">
        {delivery}
        <p className="composer-hint">Enter sends · Shift+Enter adds a line</p>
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
