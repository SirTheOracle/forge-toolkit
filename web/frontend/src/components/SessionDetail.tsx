import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import type { OperationReceipt, SessionDetailView } from "../types";
import type { ActionBody } from "../api";
import { Receipt, useActionDrafts } from "./ActionCards";
import Composer from "./Composer";
import SessionDetailsPanel from "./SessionDetailsPanel";
import { StageLine, SummaryStrip, TranscriptPanel } from "./OrchestratorView";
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
}

/** Outcomes of these open Details once per request id and render inside it. */
const DETAILS_ACTIONS = new Set(["park", "resolve", "ack"]);
const OPENED = "forge-web.diagnostics-opened";
const CAVEAT = "A request: sends a fixed phrase to pane 0. It does not kill tmux or any running worker.";

function OutcomeView({ outcome }: { outcome: Outcome }) {
  return (
    <>
      {outcome.recovery}
      {outcome.receipt && <Receipt receipt={outcome.receipt} />}
      {outcome.error && <p role="alert">{outcome.error}</p>}
    </>
  );
}

/** The session pane (plan §3.4): header, stage line, summary strip, the conversation or Details,
 * and the docked reply box. */
export default function SessionDetail(props: Props) {
  const { detail, outcome } = props;
  const [open, setOpen] = useState(false);
  const drafts = useActionDrafts(detail.identity.key);
  const disabled = props.busy || !props.mutationsEnabled;
  const inDetails = Boolean(outcome && DETAILS_ACTIONS.has(outcome.action));
  const input = useRef<HTMLTextAreaElement | null>(null);
  const noop = useRef((_key: string | undefined) => undefined).current;
  const reply = useReplyTarget(detail, props.chosenAsk, props.onChooseAsk ?? noop);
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
          {detail.stage.active_pipeline && <span className="session-pipeline">{detail.stage.active_pipeline}</span>}
        </div>
        <div className="session-actions">
          <button disabled={disabled} title={CAVEAT} onClick={() => props.onAction("pause", { control: "pause" })}>Pause</button>
          <button disabled={disabled} title={CAVEAT} onClick={() => props.onAction("stop", { control: "stop" })}>Stop</button>
          <button aria-expanded={open} onClick={() => toggle(!open)}>Details</button>
        </div>
      </header>
      <div className="session-summary">
        <StageLine view={detail.orchestrator} stage={detail.stage} />
        <SummaryStrip detail={detail} />
      </div>
      <TranscriptPanel detail={detail} hidden={open} />
      {open && (
        <SessionDetailsPanel detail={detail} mutationsEnabled={props.mutationsEnabled} onAction={props.onAction}
          busy={props.busy} receipt={null} problem={null} drafts={drafts} onInsertResume={insertResume}
          outcome={outcome && inDetails ? <OutcomeView outcome={outcome} /> : null} />
      )}
      <footer className="composer-dock">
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
