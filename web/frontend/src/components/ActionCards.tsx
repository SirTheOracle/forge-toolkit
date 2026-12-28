import { useEffect, useId, useRef, useState } from "react";
import type { ReactNode } from "react";
import type { ActionBody } from "../api";
import type { AskCard, OperationReceipt, SessionDetailView } from "../types";
import { actionableAsks } from "../session";
import Icon from "./Icon";

/** A native permission/trust selector cannot be answered by a pane-0 dispatch. */
export const TERMINAL_REQUIRED = new Set(["NEEDS-PERMISSION"]);

type OnAction = (action: string, body: Omit<ActionBody, "request_id" | "revision">) => void;

export interface ActionDrafts {
  answers: Record<string, string>;
  setAnswers: (v: Record<string, string>) => void;
}

/** The owner of park/resolve note drafts. Asks are answered through the composer; this state
 * persists per session handle exactly where it always did, so notes survive the 2 s poll, a
 * session switch and a reload. */
export function useActionDrafts(sessionKey: string): ActionDrafts {
  const draftKey = `forge-web.action-drafts:${sessionKey}`;
  const [answers, setAnswerState] = useState<Record<string, string>>(() => {
    try { return JSON.parse(window.sessionStorage.getItem(draftKey) || "{}"); } catch { return {}; }
  });
  const setAnswers = (v: Record<string, string>) => { setAnswerState(v); window.sessionStorage.setItem(draftKey, JSON.stringify(v)); };
  return { answers, setAnswers };
}

interface Props {
  detail: SessionDetailView;
  mutationsEnabled: boolean;
  onAction: OnAction;
  busy: boolean;
  receipt: OperationReceipt | null;
  problem: string | null;
  drafts?: ActionDrafts;
  /** "Insert forge-resume": puts the command in the composer as a plain message. */
  onInsertResume?: () => void;
}

const ACTION_LABEL: Record<string, string> = {
  message: "Message", answer: "Answer", "answer-terminal": "Option", dismiss: "Dismiss", park: "Park", resolve: "Resolve", ack: "Acknowledge",
  pause: "Pause pipeline request", stop: "Stop pipeline request", clear: "Clear context",
  spawn: "New session", end: "End session", finish: "Finish cleanup",
};

function receiptVerdict(receipt: OperationReceipt) {
  const c = receipt.components;
  const busy = receipt.state === "queued" || receipt.state === "running";
  const clean = receipt.state === "exited" && receipt.rc === 0 && c.delivered !== false
    && c.cleanup !== "failed" && c.cleanup !== "unknown" && !c.offers_redispatch && !receipt.uncertainty
    && c.spawn_result !== "refused_reuse"
    && (!["end", "finish"].includes(receipt.action) || c.end_result === "ended");
  const tone = busy ? "busy" : clean ? "ok" : "warn";
  const label = ACTION_LABEL[receipt.action] ?? receipt.action;
  const verdict = busy ? "in progress…"
    : receipt.state === "refused" ? "refused"
    : clean ? (c.delivered === true ? "delivered" : "done")
    : "check the result";
  return { tone, label, verdict };
}

/** Only an ordinary delivery with no extra outcome to inspect can use the footer disclosure.
 * Control, terminal-option, cleanup and acknowledgement records stay on their action surfaces. */
export function deliveryLabel(receipt: OperationReceipt): string | null {
  const { tone, label, verdict } = receiptVerdict(receipt);
  if (!["message", "answer"].includes(receipt.action) || tone !== "ok" || verdict !== "delivered"
      || receipt.duplicate || receipt.truncated_output || receipt.components.refusal_code
      || receipt.components.finalize === "deferred") return null;
  // forge dispatch writes bookkeeping to stderr even on success. Keep every byte in the
  // Technical record, and classify any line beyond these exact success diagnostics as a warning.
  const dispatchRecord = /^dispatch_id=cc-\d{8}T\d{6}Z-[0-9a-f]{6} mode=(?:inline|pointer)$/;
  const answerCleanup = /^forge: answer-cleanup ask=\S+ slug=\S+ stage=\S+ outcome=(consumed|noop) rc=0 capture=ok$/;
  const stderr = receipt.stderr.trim();
  if (stderr) {
    const lines = stderr.split(/\r?\n/);
    const dispatch = lines.pop()!;
    if (!dispatchRecord.test(dispatch)) return null;
    if (lines.length > 0) {
      const cleanup = answerCleanup.exec(lines[0]!);
      if (lines.length !== 1 || receipt.action !== "answer" || !cleanup
        || cleanup[1] !== receipt.components.cleanup) return null;
    }
  }
  return `${label} delivered`;
}

/** The action result, server summary and technical record. */
export function Receipt({ receipt, showTechnical = false }: { receipt: OperationReceipt; showTechnical?: boolean }) {
  const c = receipt.components;
  const { tone, label, verdict } = receiptVerdict(receipt);
  const hasFacts = c.delivered !== null || c.cleanup || c.lock_release_state || c.finalize
    || c.ack_outcome || c.spawn_result || receipt.stdout || receipt.stderr;
  return (
    <div className={`card receipt receipt-${tone}`}>
      <h3>
        <span className="receipt-mark" aria-hidden="true" />
        {label}: {verdict}
        {receipt.duplicate && " · duplicate request (nothing was launched twice)"}
      </h3>
      <p>{receipt.summary}</p>
      {c.offers_redispatch && (
        <p className="bad">
          Delivery failed after the answer was recorded. Re-deliver with a PLAIN message — do
          not answer the ask again; it is already archived.
        </p>
      )}
      {receipt.uncertainty && <p className="stale">{receipt.uncertainty}</p>}
      {receipt.truncated_output && <p className="stale">The retained technical output was clipped.</p>}
      {hasFacts && (
        // An acknowledgement's record is its result (what was cleared), so it starts open.
        <details className="receipt-details" open={showTechnical || tone === "warn" || receipt.action === "ack"}>
          <summary>Technical record</summary>
          <dl className="fact">
            {c.delivered !== null && (
              <>
                <dt>Delivered</dt>
                <dd className={c.delivered ? "good" : "bad"}>{c.delivered ? "yes" : "no"}</dd>
              </>
            )}
            {c.cleanup && (
              <>
                <dt>Callback cleanup</dt>
                <dd className={c.cleanup === "failed" ? "bad" : ""}>{c.cleanup}</dd>
              </>
            )}
            {c.lock_release_state && (
              <>
                <dt>Infra lock release</dt>
                <dd>{c.lock_release_state}</dd>
              </>
            )}
            {c.finalize && (
              <>
                <dt>Finalize</dt>
                <dd>{c.finalize}</dd>
              </>
            )}
            {c.ack_outcome && (
              <>
                <dt>Ack outcome</dt>
                <dd className={c.ack_outcome === "applied" ? "good" : "stale"}>
                  {c.ack_outcome}
                  {c.ack_applied_count !== null && ` · ${c.ack_applied_count} applied`}
                </dd>
              </>
            )}
            {c.spawn_result && (
              <>
                <dt>Spawn</dt>
                <dd>{c.spawn_result}</dd>
              </>
            )}
          </dl>
          {receipt.stdout && <pre>{receipt.stdout}</pre>}
          {receipt.stderr && <pre>{receipt.stderr}</pre>}
        </details>
      )}
    </div>
  );
}

/** Who the answer goes to, in the owner's words. */
export function askRecipient(ask: Pick<AskCard, "worker">): string {
  return ask.worker ?? "the worker that asked";
}

/** What the asking worker does with the answer: the stage it is waiting in, when known. */
function continuation(ask: Pick<AskCard, "stage" | "slug">): string {
  if (ask.stage && ask.slug) return `continue ${ask.stage} on ${ask.slug}`;
  if (ask.stage) return `continue ${ask.stage}`;
  return "continue its work";
}

/** A Forge ask is always answered in free text, but its question may list choices (1. / a) / -). */
export function listsOptions(ask: Pick<AskCard, "question_text" | "snippet">): boolean {
  const text = ask.question_text ?? ask.snippet;
  return (text.match(/^\s*(?:\d+[.)]|[A-Za-z][.)]|[-*•])\s+\S/gm) ?? []).length >= 2;
}

export type AnswerPhase = "open" | "sending" | "failed";

/** The inline answer area on a question card: who gets the answer, what happens next, the text
 * box, Send answer and Cancel. Sending and failure keep it in place, so nothing moves away from
 * where the owner clicked. */
export function AnswerArea({ ask, phase, draft, onDraftChange, onSend, onCancel, reason, disabled, technical }: {
  ask: AskCard;
  phase: AnswerPhase;
  draft: string;
  onDraftChange: (value: string) => void;
  onSend: () => void;
  onCancel: () => void;
  /** Why the last send failed (phase "failed"). */
  reason?: string | null;
  /** Sending is turned off (mutations disabled), or another action is in flight. */
  disabled: boolean;
  technical?: ReactNode;
}) {
  const box = useRef<HTMLTextAreaElement>(null);
  const id = useId();
  const who = askRecipient(ask);
  const sending = phase === "sending";
  const canSend = !disabled && !sending && Boolean(draft.trim());
  useEffect(() => { box.current?.focus(); }, []);
  return (
    <div className={`answer-area answer-${phase}`} role="group" aria-label={`Answer ${who}'s question`}>
      <p className="answer-route" id={`${id}-route`}>
        Your answer goes to <strong>{who}</strong> and lets it {continuation(ask)}.
      </p>
      <label className="answer-label" htmlFor={`${id}-text`}>
        Your answer <span className="answer-kind">{listsOptions(ask)
          ? "The question lists options. Type the one you pick, or write your own answer."
          : "Free text. Type your answer in your own words."}</span>
      </label>
      <textarea id={`${id}-text`} ref={box} rows={3} value={draft} readOnly={sending} aria-label={`Your answer to ${who}`}
        aria-describedby={`${id}-route`}
        onChange={(event) => onDraftChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Escape" && !sending) { event.preventDefault(); onCancel(); return; }
          if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && canSend) { event.preventDefault(); onSend(); }
        }} />
      {phase === "failed" && (
        <div className="answer-status answer-status-bad" role="alert">
          <strong>Your answer was not delivered.</strong> {reason || "The worker did not receive it."}{" "}
          Your text is still in the box: send it again, or cancel.
          {technical}
        </div>
      )}
      {sending && (
        <p className="answer-status" role="status">
          <span className="answer-spinner" aria-hidden="true" />Sending your answer to {who}…
        </p>
      )}
      <div className="answer-actions">
        <button type="button" className="primary" disabled={!canSend} onClick={onSend}>
          {sending ? "Sending answer…" : phase === "failed" ? "Send answer again" : "Send answer"}
        </button>
        <button type="button" disabled={sending} onClick={onCancel}>Cancel</button>
        <span className="answer-hint">⌘Enter sends · Esc cancels</span>
      </div>
      {!disabled || sending ? null : <p className="composer-note">Sending is turned off right now</p>}
    </div>
  );
}

/** What became of an answer once its question has left the tray: delivered, or closed before it
 * could be sent. Stays until the owner closes it. */
export function AnswerResult({ kind, ask, keptDraft, receipt, onClose }: {
  kind: "sent" | "closed";
  ask: Pick<AskCard, "ask_id" | "worker" | "stage" | "slug">;
  /** Closed only: the unsent text is kept in the reply box as a plain message. */
  keptDraft?: boolean;
  /** Sent only: the delivery's receipt, behind a Technical record disclosure. */
  receipt?: OperationReceipt;
  onClose: () => void;
}) {
  const who = askRecipient(ask);
  return (
    <div className={`card answer-result answer-result-${kind}`} role="status">
      <div className="answer-result-head">
        <Icon name={kind === "sent" ? "circle-check" : "info"} />
        <strong>{kind === "sent" ? `Answer sent to ${who}` : "This question is closed"}</strong>
        <button type="button" className="text-button" onClick={onClose}>Close</button>
      </div>
      <p>
        {kind === "sent"
          ? <>{who} has your answer and can {continuation(ask)}. The question is answered, so it leaves this list.</>
          : <>{who} no longer needs an answer to {ask.ask_id}, so nothing was sent.
              {keptDraft ? " Your text is kept in the reply box below as a plain message to the orchestrator." : ""}</>}
      </p>
      {receipt && (
        <details className="receipt-details"><summary>Technical record</summary><Receipt receipt={receipt} showTechnical /></details>
      )}
    </div>
  );
}

/** Structured Forge asks. Answer opens an inline answer area on the card (`renderAnswer`), which
 * POSTs `answer` with the ask's server handle. A non-actionable (closed or foreign) ask has no
 * Answer button. */
export function AskCards({ asks, onAnswer, onDismiss, busy, mutationsEnabled, collapsed = true, answeringKey, renderAnswer }: {
  asks: SessionDetailView["asks"];
  onAnswer?: (key: string) => void;
  onDismiss: OnAction;
  busy: boolean;
  mutationsEnabled: boolean;
  collapsed?: boolean;
  /** The ask whose answer area is open. */
  answeringKey?: string;
  renderAnswer?: (ask: AskCard) => ReactNode;
}) {
  const disabled = busy || !mutationsEnabled;
  return <>{asks.map((ask) => {
    const answering = ask.actionable && answeringKey === ask.object_key;
    return (
    <div className={`${ask.actionable ? "card needs-you ask-block" : "card ask-block"}${answering ? " answering" : ""}`} key={ask.object_key}>
      <div className="ask-row">
        <strong title={`Ask ${ask.ask_id} · ${ask.mode}`}>
          {ask.worker ? `Question from ${ask.worker}` : "Question"}
        </strong>
        {(ask.slug || ask.stage) && <span className="ask-context">{[ask.slug, ask.stage].filter(Boolean).join(" / ")}</span>}
        <span className="ask-snippet">{(ask.question_text ?? ask.snippet).split("\n", 1)[0]}</span>
        {ask.actionable && !answering && <button className="ask-answer" disabled={disabled} aria-expanded={false}
          onClick={() => onAnswer?.(ask.object_key)}>Answer</button>}
        {!answering && <button className="ask-dismiss" disabled={disabled} onClick={() => onDismiss("dismiss", { ask_key: ask.object_key })}>Dismiss</button>}
      </div>
      <details open={!collapsed || answering}>
        <summary>Show question</summary>
        <p className="provenance">{[ask.text_label, `Ask ${ask.ask_id}`, ask.mode, ask.slug, ask.stage].filter(Boolean).join(" · ")}</p>
        <pre style={{ maxHeight: answering ? "12rem" : "40vh", overflow: "auto" }}>{ask.question_text ?? ask.snippet}</pre>
        {ask.text_state === "truncated" && <p className="stale">The saved question was clipped; the remainder was never retained and is not generated here.</p>}
        {!ask.actionable && <p className="stale">{ask.ownership_note || "This question is closed and cannot be answered."}</p>}
      </details>
      {answering && renderAnswer?.(ask)}
    </div>
    );
  })}</>;
}

/** Keep a single ask directly reachable. A list disclosure gives multiple asks one dock row. */
export function QuestionTray({ detail, result, ...props }: Omit<Parameters<typeof AskCards>[0], "asks"> & {
  detail: SessionDetailView;
  /** A sent or closed answer whose question may already be gone. */
  result?: ReactNode;
}) {
  const asks = actionableAsks(detail);
  const first = asks[0];
  if (!first) return result ? <div className="question-tray">{result}</div> : null;
  const cards = <AskCards asks={asks} {...props} />;
  const answering = asks.some((ask) => ask.object_key === props.answeringKey);
  return (
    <div className={answering ? "question-tray answering" : "question-tray"}>
      {result}
      {asks.length === 1 ? cards : (
        <details className="questions-list" open={answering || undefined}>
          <summary>
            <Icon name="message-square" />
            <strong>{asks.length} questions</strong>
            <span className="ask-snippet">{[first.worker, first.stage, first.snippet].filter(Boolean).join(" · ")}</span>
          </summary>
          {cards}
        </details>
      )}
    </div>
  );
}

/** Asks that cannot be answered from this page, folded away until asked for (Details). */
export function ReadOnlyAsks({ detail, onAction, busy, mutationsEnabled }: {
  detail: SessionDetailView;
  onAction: OnAction;
  busy: boolean;
  mutationsEnabled: boolean;
}) {
  const readOnly = detail.asks.filter((ask) => !ask.actionable);
  if (readOnly.length === 0) return null;
  return (
    <details className="older-asks">
      <summary>{readOnly.length === 1 ? "1 other ask that cannot be answered from this page" : `${readOnly.length} other asks that cannot be answered from this page`}</summary>
      <AskCards asks={readOnly} onDismiss={onAction} busy={busy} mutationsEnabled={mutationsEnabled} />
    </details>
  );
}

/** Session controls inside Details: park/resolve, ack, and the pause/stop explanation. Pause and
 * Stop themselves are in the session header. */
export default function ActionCards(props: Props) {
  const { detail, mutationsEnabled, onAction, busy, receipt, problem, onInsertResume } = props;
  const own = useActionDrafts(detail.identity.key);
  const { answers, setAnswers } = props.drafts ?? own;
  const [scope, setScope] = useState<"session" | "slug" | "root_basename" | "root">("session");
  const disabled = busy || !mutationsEnabled;

  const ack = detail.ack_scopes?.[scope] ?? (scope === "session" ? detail.ack_scope : null);

  return (
    <>
      {problem && <p className="bad">{problem}</p>}
      {receipt && <Receipt receipt={receipt} />}

      {[...(detail.stage.current_pending ? [detail.stage.current_pending] : []),
         ...detail.stage.concurrent_pending, ...detail.stage.parked].map(entry => (
        <div className="card" key={entry.object_key}>
          <h3>{entry.parked_at ? "Resolve parked" : "Park pending"} · {entry.slug}/{entry.stage}</h3>
          <textarea aria-label={`note ${entry.slug}/${entry.stage}`}
            value={answers[entry.object_key] ?? ""}
            onChange={e => setAnswers({ ...answers, [entry.object_key]: e.target.value })} />
          <button disabled={disabled || (!entry.parked_at && !answers[entry.object_key]?.trim())}
            onClick={() => onAction(entry.parked_at ? "resolve" : "park", {
              pending_key: entry.object_key,
              [entry.parked_at ? "note" : "reason"]: answers[entry.object_key] ?? "",
            })}>{entry.parked_at ? "Resolve" : "Park"}</button>
          <p className="provenance">Selected pending identity and displayed callback bytes are revalidated before mutation.</p>
        </div>
      ))}

      <div className="card">
        <h3>Acknowledge</h3>
        <label>Scope <select aria-label="Ack scope" value={scope} onChange={e => setScope(e.target.value as typeof scope)}>
          <option value="session">this session</option><option value="slug">active pipeline</option><option value="root_basename">this root's basename</option><option value="root">this full root</option>
        </select></label>
        {!ack || !ack.available ? (
          <p className="stale">
            Ack is disabled: {ack?.unavailable_reason ?? "no board scope is available"}.
          </p>
        ) : (
          <>
            <ul className="feed">
              {ack.visible.map((row) => (
                <li key={row.condition + row.msg}>
                  {row.condition} — {row.msg}
                  {row.acked && <span className="provenance"> · already acked</span>}
                </li>
              ))}
            </ul>
            {ack.outside_fleet_count > 0 && (
              <p className="stale">
                Plus {ack.outside_fleet_count} matching condition(s) outside this fleet.
              </p>
            )}
            {/* NOT "up to N": the count can go UP as well as down. */}
            <p className="provenance">{ack.estimate_note}</p>
            <p className="provenance">
              Acknowledging hides board rows only. It never dismisses a terminal dialog shown in the
              Summary.
            </p>
            <div className="actions">
              <button disabled={disabled} onClick={() => onAction("ack", { scope })}>
                Acknowledge {ack.target}
              </button>
            </div>
          </>
        )}
      </div>

      <div className="card">
        <h3>Control</h3>
        <p className="provenance">
          Pause pipeline and Stop pipeline send the same fixed phrases as before and leave the session open.
          Neither closes tmux. End session, in the session header, closes the session after confirmation.
          Resume with <code>forge-resume</code> through the reply box; nothing here bypasses verify.
        </p>
        {onInsertResume && (
          <div className="actions">
            <button disabled={disabled} onClick={onInsertResume}
              title="Puts the command forge-resume in the reply box as a plain message. Sending it restarts a paused pipeline.">
              Insert forge-resume
            </button>
          </div>
        )}
        <details className="composer-help">
          <summary>How sending works</summary>
          <p className="provenance">
            Your message goes to this session's orchestrator (pane 0), the same as typing it there.
            It is a plain message unless you chose to answer a question in the line above the box.
            An unsent draft is kept when you switch sessions or reload the page. It is cleared only
            once this exact message is confirmed delivered and you have not edited it since.
          </p>
        </details>
      </div>
    </>
  );
}
