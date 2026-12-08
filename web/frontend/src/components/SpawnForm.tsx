import type { ReactNode } from "react";
import type { FleetSnapshot, OperationReceipt } from "../types";
import { Receipt } from "./ActionCards";

interface Props {
  snapshot: FleetSnapshot | undefined;
  /** The chosen project id ("" when there is none). */
  projectId: string;
  onProject: (value: string) => void;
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

/** "Start a new session" (plan §3.7). One component, rendered in one place at a time. A session
 * is always started in a saved project; the receipt summary carries the C9/C11 report in full. */
export default function SpawnForm({ snapshot, projectId, onProject, name, onName, busy, onStart, receipt, error, recovery,
  open, forced, onToggle }: Props) {
  const items = snapshot?.projects?.items ?? [];
  const chosen = items.find((p) => p.id === projectId);
  const body = (
    <>
      {items.length === 0 ? <p className="spawn-none">Add a project first.</p> : (
        <label>Project <select aria-label="Spawn project" value={projectId} onChange={(e) => onProject(e.target.value)}>
          {items.map((p) => (
            <option key={p.id} value={p.id} disabled={!p.launchable} title={p.launchable ? p.directory : p.launch_blocker}>
              {p.name} · {p.directory}
            </option>
          ))}
        </select></label>
      )}
      <label>Session name (optional — an existing name resumes its worktree) <input aria-label="Spawn name" value={name} onChange={(e) => onName(e.target.value)} /></label>
      <button disabled={!snapshot?.mutations_enabled || !chosen || !chosen.launchable || busy} onClick={onStart}>Start session</button>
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
