import type { ReactNode } from "react";
import type { FleetSnapshot, OperationReceipt } from "../types";
import { Receipt } from "./ActionCards";

interface Props {
  snapshot: FleetSnapshot | undefined;
  root: string;
  onRoot: (value: string) => void;
  name: string;
  onName: (value: string) => void;
  busy: boolean;
  onStart: () => void;
  receipt?: OperationReceipt;
  error?: string;
  recovery?: ReactNode;
  /** Forced open while no session is live; otherwise the owner opens and closes it. */
  open: boolean;
  forced: boolean;
  onToggle: (open: boolean) => void;
}

/** "Start a new session" (plan §3.7). One component, rendered in one place at a time. */
export default function SpawnForm({ snapshot, root, onRoot, name, onName, busy, onStart, receipt, error, recovery,
  open, forced, onToggle }: Props) {
  const body = (
    <>
      <label>Project <select aria-label="Spawn root" value={root} onChange={(e) => onRoot(e.target.value)}>
        {snapshot?.spawn_roots.map((r) => <option key={r.key} value={r.key}>{r.label} · {r.root}</option>)}
      </select></label>
      <label>Name (optional) <input aria-label="Spawn name" value={name} onChange={(e) => onName(e.target.value)} /></label>
      <button disabled={!snapshot?.mutations_enabled || !root || busy} onClick={onStart}>Start session</button>
      {receipt && <Receipt receipt={receipt} />}
      {error && <p role="alert">{error}</p>}{recovery}
    </>
  );
  if (forced) {
    return (
      <section className="spawn spawn-main" aria-label="Start a new session">
        <h2>Start a new session</h2>
        {body}
      </section>
    );
  }
  return (
    <details className="spawn" open={open} onToggle={(e) => onToggle((e.currentTarget as HTMLDetailsElement).open)}>
      <summary>Start a new session</summary>
      {body}
    </details>
  );
}
