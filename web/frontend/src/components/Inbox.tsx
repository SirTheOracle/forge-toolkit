import type { FleetSnapshot } from "../types";
import type { InboxRow as Row } from "../inbox";
import { STATE_WORD, statusOf } from "../inbox";

interface RowProps {
  row: Row;
  selected: boolean;
  onSelect: (key: string) => void;
  /** The saved project this session belongs to, if any (command-center-project-sessions). */
  project?: string;
}

/** One inbox row (plan §3.3). Render-only: every field comes from buildInbox. */
export function InboxRow({ row, selected, onSelect, project }: RowProps) {
  const { card } = row;
  const status = statusOf(card);
  const named = card.identity.label !== card.identity.name;
  const slug = card.stage.active_pipeline ?? "no pipeline";
  const lead = row.group === "needs" ? row.reason : STATE_WORD[status];
  const title = [
    `${card.identity.root} · tmux session ${card.identity.session_id}`,
    named ? card.identity.label : null,
    named && card.identity.label_source === "root_basename" && card.identity.repo_alias ? `repo: ${card.identity.repo_alias}` : null,
    project ? `project: ${project}` : null,
    card.identity.ephemeral ? "test session" : null,
  ].filter(Boolean).join(" · ");
  const tag = (
    <>
      {card.identity.ephemeral && <span className="row-project row-test" title="Rooted in a temp directory (a test fixture)">test</span>}
      {project && <span className="row-project">{project}</span>}
    </>
  );
  const suffixes = (
    <>
      {row.group === "needs" && row.more > 0 && <span className="row-more"> · +{row.more} more</span>}
      {row.alerts.length > 0 && (
        <span className="row-alerts" title={row.alerts.map((a) => `${a.condition}: ${a.msg}`).join("\n")}>
          {" · "}{row.alerts.length === 1 ? "1 alert" : `${row.alerts.length} alerts`}
        </span>
      )}
      {card.partial_startup && <span className="row-partial"> · partial startup</span>}
    </>
  );
  return (
    <button
      className={`session row-${row.group}`}
      aria-pressed={selected}
      aria-label={`${card.identity.name} · ${slug} · ${lead}: ${row.main}`}
      title={title}
      onClick={() => onSelect(row.key)}
    >
      {row.group === "needs" ? (
        <>
          <span className="row-top">
            <span className="row-reason">{row.reason}</span>
            <span className="row-name">{card.identity.name}</span>
            {tag}
            {row.covered
              ? <span className="row-wait">Reply sent</span>
              : row.wait && <span className="row-wait" title={`Waiting ${row.waitBasis ?? ""}`.trim()}>{row.wait}</span>}
          </span>
          <span className="row-main">{row.main}</span>
          <span className="row-context">{row.context}{suffixes}</span>
        </>
      ) : (
        <>
          <span className="row-top">
            <span className="row-name">{card.identity.name}</span>
            {tag}
            {row.context && <span className="row-meta">{row.context}</span>}
          </span>
          <span className={row.warning ? "row-main row-warning" : "row-main"}>{row.main}{suffixes}</span>
        </>
      )}
    </button>
  );
}

interface Props {
  fleet: FleetSnapshot | null;
  /** Rows from the coherent pair; null until the first pair has settled. */
  rows: Row[] | null;
  selected: string | null;
  onSelect: (key: string) => void;
  /** Session handle → project name (projects.projectNames). */
  projectNames?: Record<string, string>;
}

/** The inbox: "Needs you", then "Running without you". Root notices sit at its foot. */
export default function Inbox({ fleet, rows, selected, onSelect, projectNames }: Props) {
  if (!fleet) return <p className="unknown">Loading…</p>;
  if (fleet.sessions.length === 0) {
    return (
      <>
        <p className="inbox-empty">{fleet.tmux_state === "ok" ? "No live Forge sessions." : "Fleet unknown — tmux could not be queried."}</p>
        <RootNotices fleet={fleet} />
      </>
    );
  }
  if (!rows) return <p className="unknown">Loading sessions…</p>;
  const needs = rows.filter((row) => row.group === "needs");
  const running = rows.filter((row) => row.group === "running");
  return (
    <>
      <section className="inbox-group" aria-label="Needs you">
        <h2 className="group-head">Needs you</h2>
        {needs.length === 0 && <p className="inbox-quiet">Nothing needs you right now.</p>}
        {needs.map((row) => <InboxRow key={row.key} row={row} selected={row.key === selected} onSelect={onSelect} project={projectNames?.[row.key]} />)}
      </section>
      {running.length > 0 && (
        <section className="inbox-group" aria-label="Running without you">
          <h2 className="group-head">Running without you</h2>
          {running.map((row) => <InboxRow key={row.key} row={row} selected={row.key === selected} onSelect={onSelect} project={projectNames?.[row.key]} />)}
        </section>
      )}
      <RootNotices fleet={fleet} />
    </>
  );
}

function RootNotices({ fleet }: { fleet: FleetSnapshot }) {
  return (
    <>
      {fleet.root_notices.map((notice) => (
        <div key={notice.root} className="root-notice" aria-disabled="true">
          <div className="stale">{notice.label} (project evidence)</div>
          <div className="row-context">{notice.detail}</div>
        </div>
      ))}
    </>
  );
}
