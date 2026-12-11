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
      <ul>{(props.preview?.will_close ?? []).map((row, index) => <li key={index}>{String(row.label ?? row.kind ?? "runtime item")}</li>)}</ul>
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
