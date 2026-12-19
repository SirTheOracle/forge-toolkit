import { useEffect, useId, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { ApiProblem } from "../api";
import type { DormantSession, DormantSessions, FleetSnapshot, OperationReceipt, ProjectView } from "../types";
import { relativeAge } from "../text";
import { Receipt } from "./ActionCards";

/** The dormant-sessions query, as App holds it (SpawnForm stays presentational). `data` already
 * has the client-side live filter applied. */
export interface DormantQuery {
  status: "pending" | "error" | "success";
  data: DormantSessions | undefined;
  error: unknown;
  refetch: () => void;
}

interface Props {
  snapshot: FleetSnapshot | undefined;
  /** The chosen project id ("" when there is none). */
  projectId: string;
  onProject: (value: string) => void;
  name: string;
  onName: (value: string) => void;
  busy: boolean;
  onStart: () => void;
  /** The chosen project's not-running sessions. */
  dormant: DormantQuery;
  /** Resume one listed session by name. Resolves true when the start was sent. */
  onResume: (name: string) => Promise<boolean>;
  /** The fleet's generated_at: relative times never use the browser clock. */
  now: string | null | undefined;
  /** A Resume refused client-side because the refreshed list no longer offers that row. */
  resumeNotice?: string;
  /** Shown above the receipt when a Resume fell back to a fresh start under that name. */
  receiptNotice?: string;
  receipt?: OperationReceipt;
  error?: string;
  recovery?: ReactNode;
}

/** projects.launch_blocker() text -> a sentence fragment with no path. */
export function blockerReason(blocker: string): string {
  if (blocker.startsWith("directory missing")) return "its folder is missing";
  if (blocker.startsWith("no longer a Git repository")) return "it is no longer a Git repository";
  if (blocker.startsWith("no .claude/forge-project.yml")) return "it has no .claude/forge-project.yml";
  return "it can't be started right now";
}

function reasonText(item: DormantSession): string {
  if (item.reason === "name_in_use") return `A running session is already named ${item.name}.`;
  if (item.reason === "outside_layout") return "Made outside this project's current worktree settings, so it can't be resumed from here.";
  if (item.reason === "unsupported_name") return "Its name has characters the Command Center can't start.";
  return "";
}

function problemDetail(error: unknown): string {
  if (error instanceof ApiProblem) return error.problem.detail;
  return "The Command Center did not answer.";
}

const lowerFirst = (text: string) => text.charAt(0).toLowerCase() + text.slice(1);

/** cc-start-name-error: the backend's session-name rule (SESSION_NAME_RE in models.py), said the
 * way the backend says it. An empty name is valid: the server names the session. */
export const NAME_RULE =
  "Name can use letters, digits, - and _ only (no spaces or dots), up to 64 characters, and can't start with -.";
const NAME_RE = /^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$/;
export const nameValid = (name: string) => name === "" || NAME_RE.test(name);

/** The nearest valid name, offered on a button and applied only by its click: "My Project - Headless"
 * becomes "My-Project-Headless". "" when nothing usable is left. */
export function suggestName(name: string): string {
  return name.trim().replace(/[^A-Za-z0-9_-]+/g, "-").replace(/-{2,}/g, "-").replace(/^-+|-+$/g, "").slice(0, 64);
}

/** "Start a new session" (plan §3.7; cc-start-session-picker), shown in the popover anchored to
 * New session in the Sessions header (D7). Two choices for the chosen project: resume one of its
 * not-running sessions, or start a new one. A session is always started in a saved project; the
 * receipt summary carries the C9/C11 report in full. */
export default function SpawnForm({
  snapshot, projectId, onProject, name, onName, busy, onStart, dormant, onResume, now, resumeNotice,
  receiptNotice, receipt, error, recovery,
}: Props) {
  const ids = useId();
  const items = snapshot?.projects?.items ?? [];
  const chosen = items.find((p) => p.id === projectId);
  const blocked = items.filter((p) => !p.launchable);
  const mutations = Boolean(snapshot?.mutations_enabled);
  const tmuxOk = snapshot?.tmux_state === "ok";
  const [resuming, setResuming] = useState<{ projectId: string; name: string } | null>(null);
  // "Resuming…" lasts from the click until that launch is no longer pending.
  const wasBusy = useRef(busy);
  useEffect(() => {
    if (wasBusy.current && !busy) setResuming(null);
    wasBusy.current = busy;
  }, [busy]);
  const nameOk = nameValid(name);
  const suggestion = nameOk ? "" : suggestName(name);
  const ruleId = `${ids}-name-rule`;
  const startDisabled = !mutations || !tmuxOk || !chosen || !chosen.launchable || busy || resuming !== null || !nameOk;
  const list = dormant.data && dormant.data.project_id === projectId ? dormant.data : undefined;
  const rows = list?.state === "ok" ? list.items : [];
  const resumeOff = !mutations || !tmuxOk || busy || resuming !== null || list?.state !== "ok";
  const typedMatch = name !== "" && rows.some((r) => r.status === "dormant" && r.name === name);
  const paused = Boolean(snapshot && !tmuxOk) || list?.state === "tmux_unavailable";
  const resume = (row: string) => {
    const mine = { projectId, name: row };
    setResuming(mine);
    void onResume(row).then((sent) => { if (!sent) setResuming(null); }, () => setResuming(null));
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!startDisabled) onStart();
  };
  const startButton = (
    <button type="submit" className="spawn-start" disabled={startDisabled}>Start session</button>
  );
  const nameField = (
    <>
      <label>Name (optional) <input aria-label="Spawn name" placeholder="Leave blank to name it automatically"
        value={name} onChange={(e) => onName(e.target.value)}
        aria-invalid={nameOk ? undefined : true} aria-describedby={nameOk ? undefined : ruleId} /></label>
      {!nameOk && (
        <div className="spawn-name-rule">
          <p id={ruleId}>{NAME_RULE}</p>
          {suggestion && <button type="button" className="fi-btn" onClick={() => onName(suggestion)}>Use {suggestion}</button>}
        </div>
      )}
    </>
  );
  // The answer to Start session sits directly under it, in whichever form is showing.
  const problemAlert = (error || recovery) ? (
    <div className="spawn-problem spawn-error" role="alert">
      {error && <p>{error}</p>}
      {recovery}
    </div>
  ) : null;

  let body: ReactNode;
  let announce = "";
  const resumeHeading = `${ids}-resume`;
  const projectName = chosen?.name ?? "";
  if (dormant.status === "error") {
    body = (
      <div className="spawn-problem" role="alert">
        <p>Couldn't load this project's sessions. {problemDetail(dormant.error)}</p>
        <button type="button" className="fi-btn" onClick={() => dormant.refetch()}>Try again</button>
      </div>
    );
  } else if (!list) {
    announce = "Looking for sessions that are not running…";
    body = <p className="spawn-status" aria-busy="true">Looking for sessions that are not running…</p>;
  } else if (list.state === "layout_unreadable") {
    body = (
      <div className="spawn-problem" role="alert">
        <p>Can't read this project's worktrees: {list.detail}</p>
        <button type="button" className="fi-btn" onClick={() => dormant.refetch()}>Try again</button>
      </div>
    );
  } else if (list.state === "tmux_unavailable") {
    announce = "Can't tell which sessions are running right now, so resuming is paused.";
    body = null;                                       // the paused line above says it
  } else if (list.state === "unlaunchable") {
    body = <p className="spawn-status">{projectName} can't start sessions: {lowerFirst(list.detail)}</p>;
  } else if (rows.length === 0) {
    announce = `Nothing to resume in ${projectName}. Start a new one below.`;
    body = <p className="spawn-status">Nothing to resume in {projectName}. Start a new one below.</p>;
  } else {
    const active = resuming && resuming.projectId === projectId ? resuming.name : null;
    announce = active ? `Resuming ${active}…` : `${rows.length} not running`;
    body = (
      <>
        <ul className="spawn-list" aria-label={`Sessions not running in ${projectName}`}>
          {rows.map((item, index) => {
            const meta = `${ids}-meta-${index}`;
            const why = `${ids}-why-${index}`;
            const age = item.last_activity ? (relativeAge(item.last_activity, now) ?? new Date(item.last_activity).toLocaleString()) : null;
            const absolute = item.last_activity ? `${new Date(item.last_activity).toLocaleString()}, from file times in the worktree` : undefined;
            const branch = item.branch ?? "branch unknown";
            return (
              <li key={`${item.status}:${item.name}`} className="spawn-row" data-status={item.status}>
                <span className="spawn-ring" aria-hidden="true" />
                <span className="spawn-name" title={item.name}>{item.name}</span>
                {item.status === "dormant"
                  ? <button type="button" className="fi-btn spawn-resume" aria-label={`Resume ${item.name}`}
                      aria-describedby={meta} disabled={resumeOff} onClick={() => resume(item.name)}>Resume</button>
                  : <span className="spawn-cant" aria-describedby={`${meta} ${why}`}>Can't resume</span>}
                <span className="spawn-meta" id={meta}>
                  <span className="spawn-branch" title={branch}>{branch}</span>
                  {active === item.name
                    ? <span className="spawn-time">Resuming…</span>
                    : age === null
                      ? <span className="spawn-time">no activity recorded</span>
                      : <time className="spawn-time" dateTime={item.last_activity!} title={absolute}>
                          <span className="fi-sr-only">last active </span>{age}</time>}
                </span>
                {item.status === "not_resumable" && <span className="spawn-reason" id={why}>{reasonText(item)}</span>}
              </li>
            );
          })}
        </ul>
      </>
    );
  }

  return (
    <section className="spawn" aria-label="Start a new session">
      <h2 className="spawn-title">Start a new session</h2>
      {items.length === 0 ? (
        <form onSubmit={submit}>
          <p className="spawn-none">Add a project first.</p>
          {nameField}
          {startButton}
          {problemAlert}
        </form>
      ) : (
        <>
          <label>Project <select aria-label="Spawn project" value={projectId} onChange={(e) => onProject(e.target.value)}>
            {items.map((p: ProjectView) => (
              <option key={p.id} value={p.id} disabled={!p.launchable} title={p.launchable ? p.directory : p.launch_blocker}>
                {p.name} · {p.directory}
              </option>
            ))}
          </select></label>
          {blocked.length > 0 && (
            <p className="spawn-note">
              Can't start sessions in: {blocked.map((p) => `${p.name} (${blockerReason(p.launch_blocker)})`).join(", ")}.
            </p>
          )}
          {snapshot && !mutations && <p className="spawn-note">Starting sessions is turned off on this server.</p>}
          {!chosen || !chosen.launchable ? (
            <form onSubmit={submit}>
              {chosen && <p className="spawn-callout">{chosen.name} can't start sessions: {blockerReason(chosen.launch_blocker)}.</p>}
              {startButton}
              {problemAlert}
            </form>
          ) : (
            <>
              <section className="spawn-zone" aria-labelledby={resumeHeading}>
                <div className="spawn-zone-head">
                  <h3 id={resumeHeading}>Resume a session</h3>
                  {list?.state === "ok" && rows.length > 0 && dormant.status !== "error" && (
                    <span className="spawn-count">{rows.length} not running</span>
                  )}
                </div>
                <p className="fi-sr-only" aria-live="polite">{announce}</p>
                {paused && <p className="spawn-status">Can't tell which sessions are running right now, so resuming is paused.</p>}
                {body}
                {resumeNotice && <p className="spawn-note">{resumeNotice}</p>}
              </section>
              <section className="spawn-zone" aria-labelledby={`${ids}-new`}>
                <h3 id={`${ids}-new`}>Start a new one</h3>
                <form onSubmit={submit}>
                  {nameField}
                  {typedMatch && <p className="spawn-hint">{name} is not running; this resumes it.</p>}
                  {startButton}
                  {problemAlert}
                </form>
              </section>
            </>
          )}
        </>
      )}
      {receiptNotice && <p className="spawn-note">{receiptNotice}</p>}
      {receipt && <Receipt receipt={receipt} />}
    </section>
  );
}
