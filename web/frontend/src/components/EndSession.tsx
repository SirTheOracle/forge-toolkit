import { useEffect, useRef } from "react";
import type { EndPreview } from "../types";

interface Props {
  name: string;
  root: string;
  preview: EndPreview | null;
  loading: boolean;
  message: string;
  disabled: boolean;
  onConfirm: (token: string) => void;
  onCancel: () => void;
}

/** Names what a `will_close` row is losing: an open-ask row (carries `question_snippet`/
 *  `ask_id`) by its question text plus slug/stage/worker, an in-flight-work row (carries
 *  `kind`) by kind/slug/stage/worker. Falls back to EndNotices.tsx's chain for any other shape. */
function willCloseLabel(row: Record<string, unknown>): string {
  const slug = row.slug ? String(row.slug) : null;
  const stage = row.stage ? String(row.stage) : null;
  const worker = row.worker ? String(row.worker) : null;
  const where = [slug, stage].filter(Boolean).join("/");
  if ("question_snippet" in row || "ask_id" in row) {
    const question = String(row.question_snippet ?? "").trim();
    const parts = ["Open question", where && `on ${where}`, worker && `from ${worker}`].filter(Boolean);
    return parts.join(" ") + (question ? `: ${question}` : "");
  }
  if ("kind" in row) {
    const kind = String(row.kind ?? "work");
    const label = kind.charAt(0).toUpperCase() + kind.slice(1);
    const parts = [label, where, worker && `worker ${worker}`].filter(Boolean);
    return parts.join(" — ");
  }
  return String(row.label ?? row.slug ?? row.kind ?? "work item");
}

export default function EndSession(props: Props) {
  const keep = useRef<HTMLButtonElement>(null);
  useEffect(() => { keep.current?.focus(); }, []);
  const facts = props.preview?.facts ?? {};
  return (
    <section className="end-session" role="group" aria-label={`Confirm ending session ${props.name}`}
      onKeyDown={(event) => { if (event.key === "Escape") props.onCancel(); }}>
      <h4>End session <code>{props.name}</code>?</h4>
      <p>{props.root}</p>
      <p className="bad">This closes the tmux session and everything running in its panes. It cannot be undone.</p>
      {props.message && <p role="status">{props.message}</p>}
      <dl className="end-facts">
        {Object.entries(facts).map(([label, fact]) => <div key={label}>
          <dt>{label.replaceAll("_", " ")}</dt>
          <dd className={fact.state === "unknown" ? "stale" : ""}>
            {fact.state === "unknown" ? "Could not check" : fact.state}{fact.detail ? ` — ${fact.detail}` : ""}
          </dd>
        </div>)}
      </dl>
      {props.preview && Object.values(facts).length > 0 && Object.values(facts).every(f => f.state === "unknown") &&
        <p role="note">None of these facts could be checked. You can still end the session; you are confirming with them unknown.</p>}
      <h5>Will be closed</h5>
      <ul>{(props.preview?.will_close ?? []).map((row, index) => <li key={index}>{willCloseLabel(row)}</li>)}</ul>
      <h5>Kept</h5>
      <ul>{(props.preview?.kept ?? []).map((item) => <li key={item}>{item}</li>)}</ul>
      <div className="actions">
        <button className="danger" disabled={props.disabled || props.loading || !props.preview}
          onClick={() => props.preview && props.onConfirm(props.preview.preview_token)}>
          End session {props.name}
        </button>
        <button ref={keep} onClick={props.onCancel}>Keep session</button>
      </div>
    </section>
  );
}
