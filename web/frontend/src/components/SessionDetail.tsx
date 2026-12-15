import { useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import type { FleetSnapshot, OperationReceipt, PaneContext, SessionDetailView, WorkersBlock } from "../types";
import { sessionLinks } from "../links";
import type { ActionBody } from "../api";
import { Receipt, useActionDrafts } from "./ActionCards";
import Composer from "./Composer";
import Icon from "./Icon";
import SessionDetailsPanel from "./SessionDetailsPanel";
import { InitiativeStrip, hasInitiative } from "./InitiativeProgress";
import { ActivityBanner, QuestionTray, TranscriptPanel } from "./OrchestratorView";
import WorkerRow from "./WorkerRow";
import { useReplyTarget } from "../hooks/useReplyTarget";

/** The latest outcome for THIS session's intent, rendered beside the control that produced it. */
export interface Outcome {
  action: string;
  requestId: string;
  receipt?: OperationReceipt;
  error?: string;
  recovery?: ReactNode;
}

type OnAction = (action: string, body: Omit<ActionBody, "request_id" | "revision">) => void;

interface Props {
  detail: SessionDetailView;
  mutationsEnabled: boolean;
  draft: string;
  draftTick: number;
  onDraftChange: (value: string) => void;
  onAction: OnAction;
  /** The composer's send; App decides whether it advances ("Send and next"). */
  onSend?: OnAction;
  sendLabel?: string;
  /** The ask chosen explicitly for this draft (an object_key), and its setter (plan §3.5). */
  chosenAsk?: string;
  onChooseAsk?: (askKey: string | undefined) => void;
  onDetailsOpen?: () => void;
  busy: boolean;
  receipt: OperationReceipt | null;
  problem: string | null;
  outcome?: Outcome | null;
  /** The session's project name: the subtitle when there is no pipeline (the mock's fallback). */
  projectName?: string | null;
  /** D6: present only for an unassigned regular session with an eligible Git repository. */
  onSaveAsProject?: () => void;
  saveAsProjectDisabled?: boolean;
  endOpen?: boolean;
  onEndOpen?: () => void;
  endPanel?: ReactNode;
  /** The Context used disclosure, held by App so it survives the keyed remount of a session
   * switch, polling and rail toggles. Without it the pane keeps its own (collapsed) state. */
  contextOpen?: boolean;
  onContextOpenChange?: (open: boolean) => void;
  /** The poll clock (the fleet's generated_at) for the banner's elapsed and observation ages. A
   * retained (stale) detail keeps its old generated_at, so it is only the fallback. */
  now?: string;
  /** cc-worker-live-activity: the selected session's block from the 1 s FLEET poll, so a worker
   * change reaches the row without a detail refetch. Undefined falls back to the detail's. */
  workers?: WorkersBlock | null;
}

/** Outcomes of these open Details once per request id and render inside it. */
const DETAILS_ACTIONS = new Set(["park", "resolve", "ack"]);
const OPENED = "forge-web.diagnostics-opened";
const CAVEAT = "Asks the orchestrator to pause after the current stage. The session stays open.";

function OutcomeView({ outcome }: { outcome: Outcome }) {
  return (
    <>
      {outcome.recovery}
      {outcome.receipt && <Receipt receipt={outcome.receipt} />}
      {outcome.error && <p role="alert">{outcome.error}</p>}
    </>
  );
}

/** How full each pane's context window is, one small meter per pane. Both agent families are
 * shown the same way: percent used. A pane whose status line could not be read shows a dash. */
export function ContextMeters({ panes }: { panes: PaneContext[] }) {
  if (panes.length === 0) return null;
  return (
      <dl className="context-meters" aria-label="Context used per pane">
      {panes.map((p) => {
        const known = p.used_pct !== null;
        const level = !known ? "unknown" : p.used_pct! >= 80 ? "high" : "ok";
        const title = known
          ? `${p.label}: ${p.used_pct}% of its context used${p.tokens ? ` (${p.tokens} tokens)` : ""}`
          : `${p.label}: context usage could not be read from this pane`;
        return (
          <div key={p.pane} className={`context-meter context-${level}`} title={title}>
            <dt>{p.label}</dt>
            <dd>
              <span className="context-track" aria-hidden="true">
                <span className="context-fill" style={{ width: `${known ? p.used_pct : 0}%` }} />
              </span>
              <span className="context-value">
                {known ? `${p.used_pct}%` : <><span aria-hidden="true">–</span><span className="fi-sr-only">unavailable</span></>}
              </span>
            </dd>
          </div>
        );
      })}
      </dl>
  );
}

/** "Context used", collapsed by default (C7): the compact line names the orchestrator's (pane 0)
 * reading; the meters show on demand. A native disclosure, so it is keyboard operable. Absent
 * when no pane was read. */
export function ContextDisclosure({ panes, open, onOpenChange }: {
  panes: PaneContext[]; open: boolean; onOpenChange: (open: boolean) => void;
}) {
  if (panes.length === 0) return null;
  const orchestrator = panes.find((p) => p.pane === 0);
  const line = !orchestrator ? null
    : orchestrator.used_pct === null ? "Orchestrator · unavailable" : `Orchestrator · ${orchestrator.used_pct}%`;
  return (
    <details className="context-disclosure" open={open}
      onToggle={(event) => { const next = event.currentTarget.open; if (next !== open) onOpenChange(next); }}>
      <summary className="context-summary">
        <span className="context-label"><Icon name="chevron-right" className="context-chevron" />Context used</span>
        {line && <span className="context-line">{line}</span>}
      </summary>
      <ContextMeters panes={panes} />
    </details>
  );
}

/** The session pane: header, the Orchestrator activity banner, the Context used disclosure, the
 * conversation or Details, and the docked reply box. */
export default function SessionDetail(props: Props) {
  const { detail, outcome } = props;
  const [open, setOpen] = useState(false);
  const [ownContext, setOwnContext] = useState(false);
  const contextOpen = props.contextOpen ?? ownContext;
  const setContextOpen = props.onContextOpenChange ?? setOwnContext;
  // Clearing cannot be undone, so the button asks once before it sends anything.
  const [confirmClear, setConfirmClear] = useState(false);
  useEffect(() => { setConfirmClear(false); }, [detail.identity.key]);
  const drafts = useActionDrafts(detail.identity.key);
  const disabled = props.busy || !props.mutationsEnabled;
  const inDetails = Boolean(outcome && DETAILS_ACTIONS.has(outcome.action));
  const input = useRef<HTMLTextAreaElement | null>(null);
  const noop = useRef((_key: string | undefined) => undefined).current;
  const reply = useReplyTarget(detail, props.chosenAsk, props.onChooseAsk ?? noop);
  // cc-initiative-progress-bar: the PR chip links through the same backend-open rule as the
  // orchestrator's messages (cc-clickable-links), never page navigation.
  const queryClient = useQueryClient();
  const shownRevision = useRef(detail.revision);
  shownRevision.current = detail.revision;
  const initiativeLinks = useMemo(() => sessionLinks(detail.identity.key, () => ({
    revision: shownRevision.current,
    serverInstance: queryClient.getQueryData<FleetSnapshot>(["fleet"])?.server_instance || null,
  })), [detail.identity.key, queryClient]);
  const initiative = hasInitiative(detail.initiative) ? detail.initiative : null;
  const toggle = (next: boolean) => {
    setOpen(next);
    if (next) props.onDetailsOpen?.();
  };

  // A park/resolve/ack outcome opens Details ONCE per request id (survives reload), so the owner
  // sees it; closing it again is respected for that same outcome.
  useEffect(() => {
    if (!outcome || !inDetails || !(outcome.receipt || outcome.error || outcome.recovery)) return;
    let seen: string[] = [];
    try { seen = JSON.parse(window.sessionStorage.getItem(OPENED) || "[]"); } catch { seen = []; }
    if (seen.includes(outcome.requestId)) return;
    window.sessionStorage.setItem(OPENED, JSON.stringify([...seen, outcome.requestId].slice(-50)));
    toggle(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [outcome, inDetails]);

  const insertResume = () => {
    props.onDraftChange("forge-resume");
    reply.choose(undefined);                       // programmatic text is a plain message
    input.current?.focus();
  };

  return (
    <div className="session-view">
      <header className="session-head">
        <div className="session-title">
          <h3 className="session-heading">{detail.identity.name}</h3>
          {(initiative || detail.stage.active_pipeline || props.projectName) && (
            <span className="session-pipeline" title={initiative?.title}>
              {initiative?.slug ?? detail.stage.active_pipeline ?? props.projectName}
            </span>
          )}
          {detail.identity.parent_session && (
            <span className="session-parent">Test session started by {detail.identity.parent_session}</span>
          )}
        </div>
        <div className="session-actions">
          {props.onSaveAsProject && (
            <button className="head-save-project" disabled={props.saveAsProjectDisabled} aria-haspopup="dialog" onClick={props.onSaveAsProject}>Save as project</button>
          )}
          <button disabled={disabled} title={CAVEAT} onClick={() => props.onAction("pause", { control: "pause" })}>Pause pipeline</button>
          <button disabled={disabled} className="danger" aria-expanded={props.endOpen}
            onClick={() => props.onEndOpen?.()}>End session</button>
          {confirmClear ? (
            <span className="confirm" role="group" aria-label="Confirm clearing the orchestrator's context">
              <span className="confirm-text">The orchestrator will forget this conversation.</span>
              <button className="confirm-yes" disabled={disabled}
                onClick={() => { setConfirmClear(false); props.onAction("clear", { control: "clear" }); }}>Clear it</button>
              <button onClick={() => setConfirmClear(false)}>Keep it</button>
            </span>
          ) : (
            <button disabled={disabled} title="Types /clear into the orchestrator's pane, so it starts fresh. Workers are not touched."
              onClick={() => setConfirmClear(true)}>Clear context</button>
          )}
          <button aria-expanded={open} onClick={() => toggle(!open)}>Details</button>
        </div>
      </header>
      {/* V-3: inside `.session-summary`, not a sibling of it, so the end dialog never claims a
          row of the fixed 4-row `.session-view` grid that the Transcript panel and composer
          dock below expect -- that mismatch is what let the Transcript label and reply box
          overlap the activity card and Context used while the dialog was open. */}
      <div className="session-summary">
        {props.endPanel}
        <InitiativeStrip initiative={initiative} status={detail.orchestrator?.summary.state} links={initiativeLinks} />
        <ActivityBanner detail={detail} now={props.now} />
        <WorkerRow block={props.workers !== undefined ? props.workers : detail.workers} />
        <ContextDisclosure panes={detail.pane_context ?? []} open={contextOpen} onOpenChange={setContextOpen} />
      </div>
      <TranscriptPanel detail={detail} hidden={open} onAnswer={props.onAction} busy={props.busy} outcome={outcome}
        mutationsEnabled={props.mutationsEnabled} />
      {open && (
        <SessionDetailsPanel detail={detail} mutationsEnabled={props.mutationsEnabled} onAction={props.onAction}
          busy={props.busy} receipt={null} problem={null} drafts={drafts} onInsertResume={insertResume}
          controls={props.onSaveAsProject && (
            <button disabled={props.saveAsProjectDisabled} aria-haspopup="dialog" onClick={props.onSaveAsProject}>Save as project</button>
          )}
          outcome={outcome && inDetails ? <OutcomeView outcome={outcome} /> : null} />
      )}
      <footer className="composer-dock">
        {!open && <QuestionTray detail={detail} onAnswer={reply.choose} onDismiss={props.onAction}
          busy={props.busy} mutationsEnabled={props.mutationsEnabled} />}
        {outcome && !inDetails && (
          <div className="dock-outcome"><OutcomeView outcome={outcome} /></div>
        )}
        <Composer detail={detail} mutationsEnabled={props.mutationsEnabled} draft={props.draft}
          onDraftChange={props.onDraftChange} onAction={props.onSend ?? props.onAction} busy={props.busy}
          sendLabel={props.sendLabel} target={reply.target} onChoose={reply.choose} notice={reply.notice}
          onDismissNotice={reply.dismiss} inputRef={input} />
      </footer>
    </div>
  );
}
