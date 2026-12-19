import { useCallback, useId, useLayoutEffect, useRef } from "react";
import type { ReactNode } from "react";
import type { OperationReceipt, SessionDetailView } from "../types";
import type { ActionBody } from "../api";
import ActionCards, { ReadOnlyAsks } from "./ActionCards";
import type { ActionDrafts } from "./ActionCards";
import Feed from "./Feed";
import SourceDrawer from "./SourceDrawer";
import { InitiativeMini, hasInitiative } from "./InitiativeProgress";
import { latestReply } from "../session";

interface Props {
  detail: SessionDetailView;
  mutationsEnabled: boolean;
  onAction: (action: string, body: Omit<ActionBody, "request_id" | "revision">) => void;
  busy: boolean;
  receipt: OperationReceipt | null;
  problem: string | null;
  drafts: ActionDrafts;
  onInsertResume: () => void;
  /** Outcomes of park, resolve and ack render here. */
  outcome?: ReactNode;
  /** A newly surfaced action result should bring the start of Actions into view. */
  actionsOutcomeId?: string | null;
}

const SECTIONS = ["Session", "Stage facts", "Actions", "Feed", "Sources"] as const;
type Section = typeof SECTIONS[number];

/** Details joins stage facts and actions with the feed and source diagnostics. */
export default function SessionDetailsPanel({ detail, drafts, onInsertResume, outcome, actionsOutcomeId, ...props }: Props) {
  const id = useId();
  const sections = useRef<Partial<Record<Section, HTMLElement | null>>>({});
  const sectionProps = (name: Section) => ({
    ref: (element: HTMLElement | null) => { sections.current[name] = element; },
    tabIndex: -1,
    id: `${id}-${SECTIONS.indexOf(name)}`,
    "aria-label": name,
    className: "details-section",
  });
  const jump = useCallback((name: Section) => {
    const section = sections.current[name];
    section?.focus({ preventScroll: true });
    section?.scrollIntoView?.({ block: "start" });
  }, []);
  useLayoutEffect(() => {
    if (actionsOutcomeId) jump("Actions");
  }, [actionsOutcomeId, jump]);
  const stage = detail.stage;
  const latest = latestReply(detail);
  const initiative = hasInitiative(detail.initiative) ? detail.initiative : null;
  return (
    <div className="details-panel" role="region" aria-label="Details">
      <div className="details-col">
        <nav className="details-nav" aria-label="Details sections">
          {SECTIONS.map((name, index) => (
            <button type="button" className="fi-btn" key={name} aria-controls={`${id}-${index}`}
              onClick={() => jump(name)}>{name}</button>
          ))}
        </nav>
        <section {...sectionProps("Session")}>
          <h3>Session</h3>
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
                  <span className="provenance">repository metadata; it does NOT name this worktree</span>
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
              <p className="unknown">No problem statement excerpt available. {detail.objective_source ?? ""}</p>
            )}
          </div>

          {/* command-center-activity-banner: the banner reports activity only; the latest captured
              reply excerpt and its provenance stay reachable here (the reply itself is in the
              transcript). Rendered as text, never HTML. */}
          <div className="card">
            <h3>Latest reply</h3>
            {latest ? (
              <>
                <p className="latest-reply">{latest.text}</p>
                <p className="provenance">
                  {[latest.age ? `Captured ${latest.age}` : "Capture time unknown", latest.note].filter(Boolean).join(" · ")}
                </p>
              </>
            ) : (
              <p className="provenance">No reply captured yet.</p>
            )}
          </div>

        </section>
        <section {...sectionProps("Stage facts")}>
          <div className="card">
            <h3>Stage facts</h3>
            <dl className="fact">
              {initiative && (
                <>
                  <dt>Initiative</dt>
                  <dd className="initiative-detail">
                    <InitiativeMini initiative={initiative} />{" "}
                    {initiative.title} · {initiative.done} of {initiative.total} steps
                    {initiative.skipped > 0 ? ` · ${initiative.skipped} skipped` : ""} · {initiative.text}
                    {initiative.prs.length > 0 && (
                      <span className="provenance"> PR state is as recorded{initiative.shown_pr ? ` (${initiative.shown_pr.recorded_at})` : ""}: a PR merged on GitHub while the session is idle still reads open until the orchestrator's next turn refreshes it.</span>
                    )}
                  </dd>
                </>
              )}
              <dt>Active slug</dt><dd>{stage.active_pipeline ?? "—"}</dd>
              <dt>Session pending stage</dt>
              <dd>
                {stage.session_pending_stage ?? <span className="unknown">unknown</span>}
                {stage.running ? " · running" : " · not shown as running"}
              </dd>
              <dt>Running evidence</dt>
              <dd className="provenance">{stage.running_evidence || "none"}</dd>
              <dt>Board stage tags</dt>
              <dd>{stage.board_stages.length > 0 ? stage.board_stages.join(", ") : <span className="unknown">none</span>}</dd>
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
              <dd>{stage.concurrent_pending.length === 0 ? "—" : stage.concurrent_pending.map((p) => `${p.slug}/${p.stage}`).join(", ")}</dd>
              <dt>Parked</dt>
              <dd>{stage.parked.length === 0 ? "—" : stage.parked.map((p) => `${p.slug}/${p.stage}`).join(", ")}</dd>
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

        </section>
        <section {...sectionProps("Actions")}>
          <h3>Actions</h3>
          {outcome}
          <ActionCards detail={detail} {...props} receipt={null} problem={null} drafts={drafts} onInsertResume={onInsertResume} />
          <ReadOnlyAsks detail={detail} onAction={props.onAction} busy={props.busy}
            mutationsEnabled={props.mutationsEnabled} />
        </section>
        <section {...sectionProps("Feed")}>
          <Feed entries={detail.feed} backlog={detail.feed_backlog} backlogDetail={detail.feed_backlog_detail} responses={detail.responses} />
        </section>
        <section {...sectionProps("Sources")}>
          <SourceDrawer sessionKey={detail.identity.key} sources={detail.sources} />
        </section>
      </div>
    </div>
  );
}
