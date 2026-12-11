import { useEffect, useRef } from "react";
import type { EndPreview } from "../types";
import { factLabel, willCloseLabel } from "../endLabels";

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
  const willClose = props.preview?.will_close ?? [];
  const tracking = props.preview?.tracking ?? null;
  const planned = tracking?.mode === "tracked" ? tracking.planned_paths : [];
  return (
    <section className="end-session card" role="group" aria-label={`Confirm ending session ${props.name}`}
      onKeyDown={(event) => { if (event.key === "Escape") props.onCancel(); }}>
      <h4>End session <code>{props.name}</code>?</h4>
      <p>{props.root}</p>
      <p className="bad">This closes the tmux session and everything running in its panes. It cannot be undone.</p>
      {props.message && <p role="status">{props.message}</p>}
      <dl className="end-facts">
        {Object.entries(facts).map(([label, fact]) => <div key={label}>
          <dt>{factLabel(label)}</dt>
          <dd className={fact.state === "unknown" ? "stale" : ""}>
            {fact.state === "unknown" ? "Could not check" : fact.state}
            {fact.detail && <span className="end-fact-detail"> — {fact.detail}</span>}
          </dd>
        </div>)}
      </dl>
      {props.preview && Object.values(facts).length > 0 && Object.values(facts).every(f => f.state === "unknown") &&
        <p role="note">None of these facts could be checked. You can still end the session; you are confirming with them unknown.</p>}
      {planned.length > 0 && <p role="note">This project tracks <code>.dev/</code>; these runtime files will change:</p>}
      {planned.length > 0 && <ul className="end-tracking">{planned.map((path) => <li key={path}>{path}</li>)}</ul>}
      <h5>Will be closed</h5>
      {willClose.length > 0
        ? <ul>{willClose.map((row, index) => <li key={index}>{willCloseLabel(row)}</li>)}</ul>
        : <p className="muted">Nothing to close.</p>}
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
