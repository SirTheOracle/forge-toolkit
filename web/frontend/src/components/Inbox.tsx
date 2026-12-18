import type { ReactNode } from "react";
import type { FleetSnapshot, ProjectView, WorkersBlock } from "../types";
import { WorkersSummary, useClientClock } from "./WorkerRow";
import { receivedAt, workersSummary } from "../workers";
import type { InboxRow as Row } from "../inbox";
import { STATE_WORD, needCount, statusOf } from "../inbox";
import type { Membership } from "../scope";
import { accentFor } from "../projects";
import Icon from "./Icon";
import { InitiativeMini, hasInitiative } from "./InitiativeProgress";

export type InboxFilter = "all" | "needs";

const STOP_CAVEAT = "Asks the orchestrator to halt the pipeline now. The session and its workers stay open. To close the session, use End session.";
const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
/** The mock's status tones: live work in the accent, background waiting in amber. */
const TONE: Partial<Record<string, string>> = { queued: "work", working: "work", waiting_work: "wait" };

interface RowProps {
  row: Row;
  selected: boolean;
  onSelect: (key: string) => void;
  /** The saved project this session belongs to (server authority), if any. */
  membership?: Membership;
  /** Its accent class (projects.accentFor). */
  accent?: string;
  /** Present on the selected row only: request a stop for THIS row's session. */
  onStop?: () => void;
  stopDisabled?: boolean;
  /** cc-worker-live-activity: this session's block from the LATEST fleet poll. */
  workers?: WorkersBlock | null;
}

/** One inbox row: name / project badge + full stage-state text (+ Test) / two-line preview. A
 * Needs-you row keeps the same layout with its reason and cues in the status slot (D8).
 * Render-only: every field comes from buildInbox. */
export function InboxRow({ row, selected, onSelect, membership, accent, onStop, stopDisabled, workers }: RowProps) {
  const { card } = row;
  // cc-worker-live-activity: "2 working, 1 at a prompt" — absent with nothing working or at a
  // prompt and when stale, so such a row (and its name) is byte-identical to before. Not Needs-you.
  const clock = useClientClock(workers ? undefined : 0);
  const summary = workers ? workersSummary(workers, receivedAt(workers, clock), clock) : null;
  const status = statusOf(card);
  const project = membership?.project.name;
  const named = card.identity.label !== card.identity.name;
  // cc-initiative-progress-bar S12 (R3): a row with a readable initiative carries, in both groups, one
  // visible group: the initiative's name, then its mini bar and count. A row attributed to an ask
  // keeps the ask's own attribution; only an unattributed row takes the initiative as its slug.
  // A plan-less row is byte-identical to before.
  const initiative = hasInitiative(card.initiative) ? card.initiative : null;
  const slug = (initiative && !row.attributed ? initiative.slug : null) ?? card.stage.active_pipeline ?? "no pipeline";
  const progress = initiative
    ? ` · initiative ${initiative.slug} (${initiative.title}): ${initiative.done} of ${initiative.total} steps` : "";
  const lead = row.group === "needs" ? row.reason : STATE_WORD[status];
  const title = [
    `${card.identity.root} · tmux session ${card.identity.session_id}`,
    named ? card.identity.label : null,
    named && card.identity.label_source === "root_basename" && card.identity.repo_alias ? `repo: ${card.identity.repo_alias}` : null,
    project ? `project: ${project}` : null,
    card.identity.ephemeral ? "test session" : null,
    card.identity.parent_session ? `started by ${card.identity.parent_session}` : null,
  ].filter(Boolean).join(" · ");
  const needs = row.group === "needs";
  return (
    <li className={selected ? "fi-row is-current" : "fi-row"} data-group={row.group}>
      <button
        type="button"
        className={`fi-session session row-${row.group}`}
        aria-pressed={selected}
        aria-label={`${card.identity.name} · ${slug} · ${lead}: ${row.main}${progress}${summary ? ` · Workers: ${summary.text}` : ""}`}
        title={title}
        onClick={() => onSelect(row.key)}
      >
        <span className="fi-row-name row-name">{card.identity.name}</span>
        <span className="fi-row-meta">
          <span className={`fi-chip row-project${accent ? ` ${accent}` : ""}`}>{project ?? "No project"}</span>
          {needs ? (
            <span className="fi-status" data-tone="needs"><span className="row-reason">{row.reason}</span>{row.context ? ` · ${row.context}` : ""}</span>
          ) : (
            <span className="fi-status" data-tone={TONE[status] ?? ""}>
              {[card.stage.session_pending_stage, capital(STATE_WORD[status])].filter(Boolean).join(" · ")}
            </span>
          )}
          {summary && <WorkersSummary summary={summary} />}
          {initiative && (
            <span className="fi-initiative">
              <span className="fi-initiative-name" title={initiative.title}>{initiative.slug}</span>
              <InitiativeMini initiative={initiative} />
            </span>
          )}
          {card.identity.ephemeral && <span className="fi-meta row-test">Test</span>}
          {needs && (row.covered
            ? <span className="fi-meta row-wait">Reply sent</span>
            : row.wait && <span className="fi-meta row-wait" title={`Waiting ${row.waitBasis ?? ""}`.trim()}>{row.wait}</span>)}
          {needs && row.more > 0 && <span className="fi-meta row-more">+{row.more} more</span>}
          {row.alerts.length > 0 && (
            <span className="fi-meta row-alerts" title={row.alerts.map((a) => `${a.condition}: ${a.msg}`).join("\n")}>
              {row.alerts.length === 1 ? "1 alert" : `${row.alerts.length} alerts`}
            </span>
          )}
          {card.partial_startup && <span className="fi-meta row-partial">partial startup</span>}
        </span>
        <span className={row.warning ? "fi-preview row-warning" : "fi-preview"} title={row.main}>{row.main}</span>
      </button>
      {selected && onStop && (
        <button type="button" className="fi-btn fi-stop" aria-label={`Request stop for ${card.identity.name}`}
          title={STOP_CAVEAT} disabled={stopDisabled} onClick={onStop}><Icon name="square" /> <span>Stop<span className="fi-stop-extra"> pipeline</span></span></button>
      )}
    </li>
  );
}

interface Props {
  fleet: FleetSnapshot | null;
  /** SCOPED rows from the coherent pair; null until the first pair has settled. */
  rows: Row[] | null;
  selected: string | null;
  onSelect: (key: string) => void;
  filter: InboxFilter;
  onFilter: (filter: InboxFilter) => void;
  /** Session handle -> project (scope.memberships). */
  members?: Map<string, Membership>;
  /** The saved projects, for the accent order. */
  projects?: ProjectView[];
  /** Stop on the selected row; `stopDisabled(key)` gates it. */
  onStop?: (key: string) => void;
  stopDisabled?: (key: string) => boolean;
}

/** The one canonical inbox: All sessions / Needs you over the scoped rows, each session once. */
export default function Inbox({ fleet, rows, selected, onSelect, filter, onFilter, members, projects, onStop, stopDisabled }: Props) {
  const filters = (count: number) => (
    <div className="fi-filters" role="group" aria-label="Inbox filter">
      <button type="button" className="fi-btn" aria-pressed={filter === "all"} onClick={() => onFilter("all")}>All sessions</button>
      <button type="button" className="fi-btn" aria-pressed={filter === "needs"} onClick={() => onFilter("needs")}>
        Needs you <span className="fi-count">{count}</span>
      </button>
    </div>
  );
  if (!fleet) return <p className="fi-empty unknown">Loading…</p>;
  const prompts = fleet.unattributed_prompt_rows ?? [];
  const render = (count: number, content: ReactNode) => (
    <>
      {filters(count + prompts.length)}
      {prompts.length > 0 && (
        <ul className="fi-session-list" aria-label="Terminal prompts without a project root">
          {prompts.map((row) => {
            const token = row.window === "0" ? `p${row.pane}` : `w${row.window}.p${row.pane}`;
            return (
              <li key={`${row.session}:${row.pane_id}`} className="fi-row fi-empty" data-group="needs">
                <strong className="fi-row-name">{row.session} · {token}</strong>
                <div className="fi-row-meta"><span className="fi-status" title={row.source}>{row.prompt_text}</span></div>
              </li>
            );
          })}
        </ul>
      )}
      {content}
    </>
  );
  if (fleet.sessions.length === 0) {
    return render(0, prompts.length === 0 && (
      <p className="fi-empty inbox-empty">{fleet.tmux_state === "ok" ? "No live Forge sessions." : "Fleet unknown — tmux could not be queried."}</p>
    ));
  }
  if (!rows) return render(0, <p className="fi-empty unknown">Loading sessions…</p>);
  const shown = filter === "needs" ? rows.filter((row) => row.group === "needs") : rows;
  const items = projects ?? fleet.projects?.items ?? [];
  return render(needCount(rows), (
    <>
      <ul id="forge-session-list" className="fi-session-list" aria-label="Sessions">
        {shown.map((row) => {
          const membership = members?.get(row.key);
          return (
            <InboxRow key={row.key} row={row} selected={row.key === selected} onSelect={onSelect} membership={membership}
              accent={accentFor(items, membership?.project.id)} onStop={onStop ? () => onStop(row.key) : undefined}
              stopDisabled={stopDisabled?.(row.key)}
              workers={fleet.sessions.find((s) => s.identity.key === row.key)?.workers ?? null} />
          );
        })}
      </ul>
      {shown.length === 0 && prompts.length === 0 && (
        <p className="fi-empty">{filter === "needs" ? "Nothing needs you right now." : "No live sessions in this selection."}</p>
      )}
    </>
  ));
}
