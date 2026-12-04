import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import type { OperationReceipt, SessionDetailView } from "../types";
import type { ActionBody } from "../api";
import ActionCards, { Receipt, useActionDrafts } from "./ActionCards";
import Composer from "./Composer";
import Feed from "./Feed";
import SourceDrawer from "./SourceDrawer";
import { Obligations, StatusBanner, SummaryBody, TranscriptPanel } from "./OrchestratorView";

/** The latest outcome for THIS session's intent, rendered beside the control that produced it. */
export interface Outcome {
  action: string;
  requestId: string;
  receipt?: OperationReceipt;
  error?: string;
  recovery?: ReactNode;
}

interface Props {
  detail: SessionDetailView;
  mutationsEnabled: boolean;
  draft: string;
  draftTick: number;
  onDraftChange: (value: string) => void;
  onAction: (action: string, body: Omit<ActionBody, "request_id" | "revision">) => void;
  busy: boolean;
  receipt: OperationReceipt | null;
  problem: string | null;
  outcome?: Outcome | null;
}

const CONTROL_ACTIONS = new Set(["park", "resolve", "ack", "pause", "stop"]);
const OPENED = "forge-web.diagnostics-opened";

function OutcomeView({ outcome }: { outcome: Outcome }) {
  return (
    <>
      {outcome.recovery}
      {outcome.receipt && <Receipt receipt={outcome.receipt} />}
      {outcome.error && <p role="alert">{outcome.error}</p>}
    </>
  );
}

export default function SessionDetail(props: Props) {
  const { detail, outcome } = props;
  const stage = detail.stage;
  const [tab, setTab] = useState<"summary" | "transcript">("summary");
  const [open, setOpen] = useState(false);
  const drafts = useActionDrafts(detail.identity.key);
  const disabled = props.busy || !props.mutationsEnabled;
  const isControl = Boolean(outcome && CONTROL_ACTIONS.has(outcome.action));

  // A control outcome opens the disclosure ONCE per request id (survives reload), so the
  // operator sees it; collapsing it again is respected for that same outcome.
  useEffect(() => {
    if (!outcome || !isControl || !(outcome.receipt || outcome.error || outcome.recovery)) return;
    let seen: string[] = [];
    try { seen = JSON.parse(window.sessionStorage.getItem(OPENED) || "[]"); } catch { seen = []; }
    if (seen.includes(outcome.requestId)) return;
    window.sessionStorage.setItem(OPENED, JSON.stringify([...seen, outcome.requestId].slice(-50)));
    setOpen(true);
  }, [outcome, isControl]);

  const state = detail.orchestrator?.summary.state ?? "unknown";
  return (
    <div className="session-view">
      <header className="session-head">
        <h3 className="session-heading">
          <span className={`heat heat-${state}`} aria-hidden="true" />
          {detail.identity.name}
          {stage.active_pipeline && <span className="session-pipeline">{stage.active_pipeline}</span>}
        </h3>
        <div className="tabs" role="tablist">
          <button role="tab" aria-selected={tab === "summary"} onClick={() => setTab("summary")}>Summary</button>
          <button role="tab" aria-selected={tab === "transcript"} onClick={() => setTab("transcript")}>Transcript</button>
        </div>
      </header>

      <div className="session-body">
      {tab === "summary" ? (
        <div className="summary-tab" role="tabpanel">
          <StatusBanner view={detail.orchestrator} />
          <SummaryBody view={detail.orchestrator} />
          <Obligations detail={detail} drafts={drafts} disabled={disabled} onAction={props.onAction}
            outcome={outcome && outcome.action === "answer" ? <OutcomeView outcome={outcome} /> : null} />
        </div>
      ) : (
        <div role="tabpanel">
          <TranscriptPanel sessionKey={detail.identity.key} view={detail.orchestrator} />
        </div>
      )}

      <div className="card disclosure">
        <button className="disclosure-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
          Session controls and diagnostics
        </button>
        {!open && <span className="disclosure-hint">Pause or stop, clear alerts, and the raw records behind this page</span>}
        {open && (
          <div className="disclosure-body">
            {outcome && isControl && <OutcomeView outcome={outcome} />}
            <dl className="fact">
              <dt>Physical root</dt>
              <dd>{detail.identity.root}</dd>
              <dt>Worktree label</dt>
              <dd>
                {detail.identity.label}{" "}
                <span className="provenance">
                  ({detail.identity.label_source === "registry_alias"
                    ? "registry alias — exact path match"
                    : "root basename"})
                </span>
              </dd>
              {detail.identity.repo_alias && detail.identity.label_source === "root_basename" && (
                <>
                  <dt>Repository</dt>
                  <dd>
                    {detail.identity.repo_alias}{" "}
                    <span className="provenance">
                      repository metadata; it does NOT name this worktree
                    </span>
                  </dd>
                </>
              )}
              <dt>tmux session id</dt>
              <dd>{detail.identity.session_id}</dd>
              <dt>Created</dt>
              <dd>{detail.identity.created}</dd>
            </dl>

            <div className="card">
              <h3>Objective</h3>
              {detail.objective_excerpt ? (
                <>
                  <p>{detail.objective_excerpt}</p>
                  <p className="provenance">{detail.objective_source}</p>
                </>
              ) : (
                <p className="unknown">
                  No problem statement excerpt available. {detail.objective_source ?? ""}
                </p>
              )}
            </div>

            <div className="card">
              <h3>Stage facts</h3>
              <dl className="fact">
                <dt>Active slug</dt><dd>{stage.active_pipeline ?? "—"}</dd>
                <dt>Session pending stage</dt>
                <dd>
                  {stage.session_pending_stage ?? <span className="unknown">unknown</span>}
                  {stage.running ? " · running" : " · not shown as running"}
                </dd>
                <dt>Running evidence</dt>
                <dd className="provenance">{stage.running_evidence || "none"}</dd>
                <dt>Board stage tags</dt>
                <dd>
                  {stage.board_stages.length > 0 ? stage.board_stages.join(", ") : (
                    <span className="unknown">none</span>
                  )}
                </dd>
                <dt>Last completed</dt>
                <dd>
                  {stage.last_stage_completed ?? "—"}
                  {stage.last_stage_status ? ` (${stage.last_stage_status})` : ""}
                </dd>
                <dt>Next-stage intent</dt>
                <dd>
                  {stage.next_stage_intent ?? "—"}{" "}
                  <span className="provenance">an intent, not a running stage</span>
                </dd>
                <dt>Concurrent pending</dt>
                <dd>
                  {stage.concurrent_pending.length === 0
                    ? "—"
                    : stage.concurrent_pending.map((p) => `${p.slug}/${p.stage}`).join(", ")}
                </dd>
                <dt>Parked</dt>
                <dd>
                  {stage.parked.length === 0
                    ? "—"
                    : stage.parked.map((p) => `${p.slug}/${p.stage}`).join(", ")}
                </dd>
              </dl>
              <p className="provenance">{stage.session_pending_source}</p>
              {stage.status_excerpt && <pre>{stage.status_excerpt}</pre>}
              {stage.ambiguous && (
                <>
                  <p className="stale">Ambiguous ownership — session stage is unknown.</p>
                  <p className="provenance">{stage.ambiguity_detail}</p>
                </>
              )}
            </div>

            <ActionCards {...props} receipt={null} problem={null} drafts={drafts} />
            <Feed
              entries={detail.feed}
              backlog={detail.feed_backlog}
              backlogDetail={detail.feed_backlog_detail}
              responses={detail.responses}
            />
            <SourceDrawer sessionKey={detail.identity.key} sources={detail.sources} />
          </div>
        )}
      </div>
      </div>

      <footer className="composer-dock">
        {outcome && !isControl && outcome.action !== "answer" && (
          <div className="dock-outcome"><OutcomeView outcome={outcome} /></div>
        )}
        <Composer {...props} />
      </footer>
    </div>
  );
}
