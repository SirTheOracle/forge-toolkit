import { useEffect, useId, useMemo, useRef, useState } from "react";
import type { CSSProperties, ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import type { AskCard, FleetSnapshot, OperationReceipt, PaneContext, SessionDetailView, WorkersBlock } from "../types";
import { sessionLinks } from "../links";
import type { ActionBody } from "../api";
import { AnswerArea, AnswerResult, deliveryLabel, QuestionTray, Receipt, useActionDrafts } from "./ActionCards";
import type { AnswerPhase } from "./ActionCards";
import Composer from "./Composer";
import Icon from "./Icon";
import SessionDetailsPanel from "./SessionDetailsPanel";
import { InitiativeStrip, hasInitiative } from "./InitiativeProgress";
import { ActivityBanner, TranscriptPanel } from "./OrchestratorView";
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
  onSaveAsProject?: (trigger: HTMLElement) => void;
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

type AskFacts = Pick<AskCard, "object_key" | "ask_id" | "worker" | "stage" | "slug">;
const askFacts = (ask: AskCard): AskFacts =>
  ({ object_key: ask.object_key, ask_id: ask.ask_id, worker: ask.worker, stage: ask.stage, slug: ask.slug });

/** Where an inline answer stands, read from the session's latest outcome. `since` is the request
 * id that was latest when Send answer was pressed, so only the answer's own outcome counts. */
export function answerProgress(outcome: Outcome | null | undefined, since: string | null, busy: boolean):
  { phase: AnswerPhase | "sent" | "idle"; reason: string | null; receipt?: OperationReceipt } {
  const own = outcome && outcome.action === "answer" && outcome.requestId !== since ? outcome : null;
  if (!own) return { phase: busy ? "sending" : "idle", reason: null };
  if (own.error) return { phase: "failed", reason: own.error, receipt: own.receipt };
  const r = own.receipt;
  if (!r || r.state === "queued" || r.state === "running") return { phase: "sending", reason: null };
  if (r.state === "exited" && r.components.delivered === true) return { phase: "sent", reason: null, receipt: r };
  return { phase: "failed", reason: r.uncertainty || r.summary || null, receipt: r };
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

/** The compact reading is the orchestrator's (pane 0), regardless of inventory order. */
export function ContextDisclosure({ panes, open, onOpenChange }: {
  panes: PaneContext[]; open: boolean; onOpenChange: (open: boolean) => void;
}) {
  const id = useId();
  if (panes.length === 0) return null;
  const pct = panes.find((pane) => pane.pane === 0)?.used_pct ?? null;
  const line = pct === null ? "Unavailable" : `${pct}%`;
  return (
    <>
      <button type="button" className="readout-toggle context-summary" aria-expanded={open}
        aria-controls={id} aria-label={`Context used · ${line}`} onClick={() => onOpenChange(!open)}>
        <span className="context-ring" aria-hidden="true" style={{ "--context-pct": `${pct ?? 0}%` } as CSSProperties} />
        <span className="context-label">Context</span>
        <span className="context-line">{line}</span>
        <Icon name="chevron-down" className="readout-chevron" />
      </button>
      <div className="context-disclosure readout-panel" id={id} hidden={!open} tabIndex={open ? 0 : undefined}>
        <ContextMeters panes={panes} />
      </div>
    </>
  );
}

/** The session pane: header, the Orchestrator activity banner, the Context used disclosure, the
 * conversation or Details, and the docked reply box. */
export default function SessionDetail(props: Props) {
  const { detail, outcome } = props;
  const [open, setOpen] = useState(false);
  const [actionsOutcomeId, setActionsOutcomeId] = useState<string | null>(null);
  const [ownContext, setOwnContext] = useState(false);
  const contextOpen = props.contextOpen ?? ownContext;
  const panes = detail.pane_context ?? [];
  const contextVisible = contextOpen && panes.length > 0;
  const setContextOpen = props.onContextOpenChange ?? setOwnContext;
  // Clearing cannot be undone, so the button asks once before it sends anything.
  const [confirmClear, setConfirmClear] = useState(false);
  const [readout, setReadout] = useState<"pipeline" | "activity" | "workers" | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const menuId = useId();
  const menu = useRef<HTMLDivElement>(null);
  const menuTrigger = useRef<HTMLButtonElement>(null);
  const keepContext = useRef<HTMLButtonElement>(null);
  const endWasOpen = useRef(false);
  const toggleReadout = (key: NonNullable<typeof readout>, next: boolean) => {
    if (contextVisible) setContextOpen(false);
    setReadout(next ? key : null);
  };

  useEffect(() => {
    if (!menuOpen) return;
    const pointer = (event: PointerEvent) => {
      if (!menu.current?.contains(event.target as Node)) setMenuOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      setMenuOpen(false);
      menuTrigger.current?.focus();
    };
    document.addEventListener("pointerdown", pointer);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", pointer);
      document.removeEventListener("keydown", escape);
    };
  }, [menuOpen]);

  useEffect(() => { if (confirmClear) keepContext.current?.focus(); }, [confirmClear]);
  useEffect(() => {
    if (endWasOpen.current && !props.endOpen && document.activeElement === document.body) menuTrigger.current?.focus();
    endWasOpen.current = Boolean(props.endOpen);
  }, [props.endOpen]);
  useEffect(() => { setConfirmClear(false); }, [detail.identity.key]);
  const drafts = useActionDrafts(detail.identity.key);
  const disabled = props.busy || !props.mutationsEnabled;
  const inDetails = Boolean(outcome && DETAILS_ACTIONS.has(outcome.action));
  const compactLabel = outcome?.receipt && !outcome.error && !outcome.recovery && !props.busy
    ? deliveryLabel(outcome.receipt) : null;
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
    else setActionsOutcomeId(null);
  };

  // Bring each new park, resolve or acknowledgement outcome into view once per request.
  useEffect(() => {
    if (!outcome || !inDetails || !(outcome.receipt || outcome.error || outcome.recovery)) return;
    let seen: string[] = [];
    try { seen = JSON.parse(window.sessionStorage.getItem(OPENED) || "[]"); } catch { seen = []; }
    if (seen.includes(outcome.requestId)) return;
    window.sessionStorage.setItem(OPENED, JSON.stringify([...seen, outcome.requestId].slice(-50)));
    setActionsOutcomeId(outcome.requestId);
    toggle(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [outcome, inDetails]);

  const closeMenu = () => {
    setMenuOpen(false);
    menuTrigger.current?.focus();
  };
  const closeClear = () => {
    setConfirmClear(false);
    menuTrigger.current?.focus();
  };
  const saveProject = (trigger: HTMLElement) => {
    closeMenu();
    props.onSaveAsProject?.(trigger);
  };

  const chooseAndFocus = (askKey: string | undefined) => {
    reply.choose(askKey);
    input.current?.focus();
  };

  // cc-ask-answer-ux: Answer opens an answer area on the question card itself. The composer's
  // target (an explicit ask choice) is the state underneath, so routing is unchanged.
  const answeringKey = reply.target.kind === "ask" ? reply.target.askKey : undefined;
  const [sent, setSent] = useState<{ ask: AskFacts; since: string | null } | null>(null);
  const [result, setResult] = useState<{ kind: "sent" | "closed"; ask: AskFacts; keptDraft: boolean; receipt?: OperationReceipt } | null>(null);
  const lastAnswering = useRef<AskFacts | null>(null);
  const answeringAsk = detail.asks.find((ask) => ask.object_key === answeringKey && ask.actionable);
  if (answeringAsk) lastAnswering.current = askFacts(answeringAsk);
  const progress = sent ? answerProgress(outcome, sent.since, props.busy) : null;
  useEffect(() => {
    if (!sent || !progress) return;
    if (progress.phase === "sent") { setResult({ kind: "sent", ask: sent.ask, keptDraft: false, receipt: progress.receipt }); setSent(null);
      reply.choose(undefined);                           // delivered: the choice is spent, whatever App still holds
      lastAnswering.current = null; }                    // its question leaving next is expected, not "closed"
    else if (progress.phase === "idle") setSent(null);
  }, [sent, progress?.phase]); // eslint-disable-line react-hooks/exhaustive-deps
  // The chosen question closed before an answer was sent: say so on the card's place.
  useEffect(() => {
    if (!reply.notice) return;
    if (sent || !lastAnswering.current) { if (result?.kind === "sent") reply.dismiss(); return; }
    setResult({ kind: "closed", ask: lastAnswering.current, keptDraft: Boolean(props.draft.trim()) });
    lastAnswering.current = null;
    reply.dismiss();
  }, [reply.notice]); // eslint-disable-line react-hooks/exhaustive-deps
  const openAnswer = (askKey: string) => { setResult(null); setSent(null); reply.choose(askKey); };
  const cancelAnswer = () => { lastAnswering.current = null; setSent(null); reply.choose(undefined); };
  const sendAnswer = (ask: AskCard) => {
    if (!props.draft.trim()) return;
    setSent({ ask: askFacts(ask), since: outcome?.requestId ?? null });
    (props.onSend ?? props.onAction)("answer", { ask_key: ask.object_key, text: props.draft });
  };
  const inlinePhase: AnswerPhase = progress && (progress.phase === "sending" || progress.phase === "failed")
    ? progress.phase : "open";
  // The inline area owns its answer's outcome while it is on screen.
  const inlineOwnsOutcome = Boolean(sent && (answeringAsk || progress?.phase === "sending"))
    || Boolean(result?.kind === "sent" && outcome?.action === "answer");
  const answerTray = !open && Boolean(answeringAsk);
  const insertResume = () => {
    props.onDraftChange("forge-resume");
    chooseAndFocus(undefined);                     // programmatic text is a plain message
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
            <button className="head-save-project" disabled={props.saveAsProjectDisabled} aria-haspopup="dialog"
              onClick={(event) => props.onSaveAsProject?.(event.currentTarget)}>Save as project</button>
          )}
          <button className="head-pause" aria-label="Pause pipeline" disabled={disabled} title={CAVEAT}
            onClick={() => props.onAction("pause", { control: "pause" })}>
            <Icon name="circle-pause" /><span>Pause<span className="action-long"> pipeline</span></span>
          </button>
          <button aria-expanded={open} onClick={() => toggle(!open)}>
            <Icon name="panel-right" />{open ? "Thread" : "Details"}
          </button>
          <div className="session-menu" ref={menu}>
            <button type="button" ref={menuTrigger} aria-label="Session actions" aria-expanded={menuOpen}
              aria-controls={menuId} onClick={() => setMenuOpen(!menuOpen)}>
              <svg width="18" height="16" viewBox="0 0 18 16" fill="currentColor" aria-hidden="true">
                <circle cx="3" cy="8" r="1.5" /><circle cx="9" cy="8" r="1.5" /><circle cx="15" cy="8" r="1.5" />
              </svg>
            </button>
            <div id={menuId} className="session-menu-panel" role="group" aria-label="Session actions" hidden={!menuOpen}>
              <div className="session-menu-heading"><strong>Session actions</strong>
                <button type="button" aria-label="Close session actions" onClick={closeMenu}><Icon name="x" /></button>
              </div>
              {props.onSaveAsProject && (
                <button className="menu-save-project" disabled={props.saveAsProjectDisabled} aria-haspopup="dialog"
                  onClick={() => { if (menuTrigger.current) saveProject(menuTrigger.current); }}>Save as project</button>
              )}
              <button className="menu-pause" disabled={disabled} title={CAVEAT}
                onClick={() => { closeMenu(); props.onAction("pause", { control: "pause" }); }}>
                <Icon name="circle-pause" /> Pause pipeline
              </button>
              <button disabled={disabled} onClick={() => { closeMenu(); props.onAction("stop", { control: "stop" }); }}>
                <Icon name="square" /> Stop pipeline
              </button>
              <button disabled={disabled} title="Types /clear into the orchestrator's pane, so it starts fresh. Workers are not touched."
                onClick={() => { closeMenu(); setConfirmClear(true); }}>Clear context</button>
              <button className="danger" disabled={disabled || !props.onEndOpen} aria-expanded={Boolean(props.endOpen)}
                onClick={() => { closeMenu(); props.onEndOpen?.(); }}>End session</button>
            </div>
          </div>
        </div>
      </header>
      {/* V-3: inside `.session-summary`, not a sibling of it, so the end dialog never claims a
          row of the fixed 4-row `.session-view` grid that the Transcript panel and composer
          dock below expect -- that mismatch is what let the Transcript label and reply box
          overlap the activity card and Context used while the dialog was open. */}
      <div className="session-summary">
        {props.endPanel}
        {confirmClear && (
          <div className="confirm" role="group" aria-label="Confirm clearing the orchestrator's context"
            onKeyDown={(event) => { if (event.key === "Escape") closeClear(); }}>
            <span className="confirm-text">The orchestrator will forget this conversation.</span>
            <button className="confirm-yes" disabled={disabled}
              onClick={() => { closeClear(); props.onAction("clear", { control: "clear" }); }}>Clear it</button>
            <button ref={keepContext} onClick={closeClear}>Keep it</button>
          </div>
        )}
        <InitiativeStrip initiative={initiative} status={detail.orchestrator?.summary.state} links={initiativeLinks}
          open={!contextVisible && readout === "pipeline"} onOpenChange={(next) => toggleReadout("pipeline", next)} />
        <div className="session-readouts">
          <ActivityBanner detail={detail} now={props.now} open={!contextVisible && readout === "activity"}
            onOpenChange={(next) => toggleReadout("activity", next)} />
          <WorkerRow block={props.workers !== undefined ? props.workers : detail.workers}
            open={!contextVisible && readout === "workers"} onOpenChange={(next) => toggleReadout("workers", next)} />
          <ContextDisclosure panes={panes} open={contextOpen}
            onOpenChange={(next) => { setReadout(null); setContextOpen(next); }} />
        </div>
      </div>
      <TranscriptPanel detail={detail} now={props.now} hidden={open} onAnswer={props.onAction} busy={props.busy} outcome={outcome}
        mutationsEnabled={props.mutationsEnabled} />
      {open && (
        <SessionDetailsPanel detail={detail} mutationsEnabled={props.mutationsEnabled} onAction={props.onAction}
          busy={props.busy} receipt={null} problem={null} drafts={drafts} onInsertResume={insertResume}
          actionsOutcomeId={actionsOutcomeId} outcome={outcome && inDetails ? <OutcomeView outcome={outcome} /> : null} />
      )}
      <footer className="composer-dock">
        {!open && <QuestionTray detail={detail} onAnswer={openAnswer} onDismiss={props.onAction}
          busy={props.busy && !sent} mutationsEnabled={props.mutationsEnabled} answeringKey={answeringKey}
          result={result ? (
            <AnswerResult kind={result.kind} ask={result.ask} keptDraft={result.keptDraft} receipt={result.receipt} onClose={() => { setResult(null); reply.dismiss(); }} />
          ) : sent && !answeringAsk && progress?.phase === "sending" ? (
            <p className="card answer-result answer-result-sending" role="status">
              <span className="answer-spinner" aria-hidden="true" />Sending your answer to {sent.ask.worker ?? "the worker that asked"}…
            </p>
          ) : null}
          renderAnswer={(ask) => (
            <AnswerArea ask={ask} phase={inlinePhase} draft={props.draft} onDraftChange={props.onDraftChange}
              onSend={() => sendAnswer(ask)} onCancel={cancelAnswer} reason={progress?.reason}
              disabled={!props.mutationsEnabled || (props.busy && !sent)}
              technical={progress?.receipt && inlinePhase === "failed" ? (
                <details className="receipt-details"><summary>Technical record</summary>
                  <Receipt receipt={progress.receipt} showTechnical /></details>
              ) : undefined} />
          )} />}
        {outcome && !inDetails && !compactLabel && !inlineOwnsOutcome && (
          <div className="dock-outcome"><OutcomeView outcome={outcome} /></div>
        )}
        {!answerTray && <Composer detail={detail} mutationsEnabled={props.mutationsEnabled} draft={props.draft}
          onDraftChange={props.onDraftChange} onAction={props.onSend ?? props.onAction} busy={props.busy}
          sendLabel={props.sendLabel} target={reply.target} onChoose={chooseAndFocus} notice={reply.notice}
          onDismissNotice={reply.dismiss} inputRef={input} workerTrayVisible={!open}
          delivery={compactLabel && outcome?.receipt && !inlineOwnsOutcome && (
            <details className="delivery-outcome" key={outcome.requestId}>
              <summary><Icon name="circle-check" />{compactLabel}</summary>
              <div className="dock-outcome"><Receipt receipt={outcome.receipt} showTechnical /></div>
            </details>
          )} />}
      </footer>
    </div>
  );
}
