import { useState } from "react";
import type { ActionBody } from "../api";
import type { OperationReceipt, SessionDetailView } from "../types";

/** A native permission/trust selector cannot be answered by a pane-0 dispatch. */
export const TERMINAL_REQUIRED = new Set(["NEEDS-PERMISSION"]);

type OnAction = (action: string, body: Omit<ActionBody, "request_id" | "revision">) => void;

export interface ActionDrafts {
  answers: Record<string, string>;
  setAnswers: (v: Record<string, string>) => void;
}

/** The ONE owner of ask-answer and park/resolve note drafts (plan Step 8). The Obligations area
 * and the diagnostics disclosure share this state; it persists per session handle exactly where
 * it always did, so drafts survive the 2 s poll, a session switch and a reload. */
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
}

const ACTION_LABEL: Record<string, string> = {
  message: "Message", answer: "Answer", park: "Park", resolve: "Resolve", ack: "Acknowledge",
  pause: "Pause request", stop: "Stop request", spawn: "New session",
};

/** The result of one action: a one-line verdict, the server's sentence, and the raw record
 * folded away unless something needs a second look. */
export function Receipt({ receipt }: { receipt: OperationReceipt }) {
  const c = receipt.components;
  const busy = receipt.state === "queued" || receipt.state === "running";
  const clean = receipt.state === "exited" && receipt.rc === 0 && c.delivered !== false
    && c.cleanup !== "failed" && !c.offers_redispatch && !receipt.uncertainty;
  const tone = busy ? "busy" : clean ? "ok" : "warn";
  const label = ACTION_LABEL[receipt.action] ?? receipt.action;
  const verdict = busy ? "in progress…"
    : receipt.state === "refused" ? "refused"
    : clean ? (c.delivered === true ? "delivered" : "done")
    : "check the result";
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
      {hasFacts && (
        // An acknowledgement's record is its result (what was cleared), so it starts open.
        <details className="receipt-details" open={tone === "warn" || receipt.action === "ack"}>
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

/** Structured Forge asks. Rendered ONCE, in the Summary's obligations area; answering still
 * POSTs `answer` with the ask's server handle. */
export function AskCards({ detail, drafts, disabled, onAction }: {
  detail: SessionDetailView; drafts: ActionDrafts; disabled: boolean; onAction: OnAction;
}) {
  const { answers, setAnswers } = drafts;
  const card = (ask: SessionDetailView["asks"][number]) => (
    <div className={ask.actionable ? "card needs-you" : "card"} key={ask.object_key}>
      <h3 title={`Ask ${ask.ask_id} · ${ask.mode}`}>
        Question from {ask.worker ?? "a worker"}
        {(ask.slug || ask.stage) && (
          <span className="ask-context">{[ask.slug, ask.stage].filter(Boolean).join(" / ")}</span>
        )}
      </h3>
      <p className="provenance">{ask.text_label} · Ask {ask.ask_id} · {ask.mode}</p>
      <pre>{ask.question_text ?? ask.snippet}</pre>
      {ask.text_state === "truncated" && (
        <p className="stale">
          The saved question was clipped; the remainder was never retained and is not
          generated here.
        </p>
      )}
      {!ask.actionable ? (
        <p className="stale">{ask.ownership_note}</p>
      ) : (
        <>
          <textarea
            aria-label={`answer ${ask.ask_id}`}
            placeholder="Type your answer"
            value={answers[ask.object_key] ?? ""}
            onChange={(event) =>
              setAnswers({ ...answers, [ask.object_key]: event.target.value })
            }
          />
          <div className="actions">
            <button
              className="primary"
              disabled={disabled || !(answers[ask.object_key] ?? "").trim()}
              onClick={() =>
                onAction("answer", {
                  ask_key: ask.object_key,
                  text: answers[ask.object_key] ?? "",
                })
              }
            >
              Answer
            </button>
          </div>
        </>
      )}
    </div>
  );
  // Asks that can be answered here are obligations. The rest are records the owner can read
  // but not act on from this page, so they stay folded away until asked for.
  const open = detail.asks.filter((ask) => ask.actionable);
  const readOnly = detail.asks.filter((ask) => !ask.actionable);
  return (
    <>
      {open.map(card)}
      {readOnly.length > 0 && (
        <details className="older-asks">
          <summary>
            {readOnly.length === 1
              ? "1 other ask that cannot be answered from this page"
              : `${readOnly.length} other asks that cannot be answered from this page`}
          </summary>
          {readOnly.map(card)}
        </details>
      )}
    </>
  );
}

/** Session controls (inside "Session controls and diagnostics"): park/resolve, ack, pause/stop. */
export default function ActionCards(props: Props) {
  const { detail, mutationsEnabled, onAction, busy, receipt, problem } = props;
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
        <div className="actions">
          <button disabled={disabled} onClick={() => onAction("pause", { control: "pause" })}>
            Pause
          </button>
          <button
            className="danger"
            disabled={disabled}
            onClick={() => onAction("stop", { control: "stop" })}
          >
            Stop
          </button>
        </div>
        <p className="provenance">
          Both send a fixed literal phrase to pane 0 and are REQUESTS. Stop does not kill tmux
          or any running worker. Resume with <code>forge-resume</code> through the composer
          below — there is no Resume or Skip control, and nothing here can bypass verify.
        </p>
      </div>
    </>
  );
}
