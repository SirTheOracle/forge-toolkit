import type { FleetSnapshot, SessionCard } from "../types";

type Status = NonNullable<SessionCard["status"]>;

const STATUS_WORD: Record<Status, string> = {
  waiting_owner: "Waiting for you",
  waiting_terminal: "Waiting in the terminal",
  working: "Working",
  queued: "Queued",
  idle: "Idle",
  unknown: "Status unconfirmed",
};

const statusOf = (card: SessionCard): Status => card.status ?? "unknown";

/** Watcher alerts that are still open. They are warnings about the session (an uncommitted
 * worktree, an old unanswered alert), NOT its status, so they never colour the status dot. */
const alertsOf = (card: SessionCard) =>
  card.board_items.filter((item) => item.row_class === "hot" && !item.acked);

/** Things the owner can actually answer: what the Summary lists, or an answerable ask. */
const owedOf = (card: SessionCard) => Math.max(card.awaiting_count ?? 0, card.open_ask_count);

/**
 * STABLE SORT, WHO NEEDS THE OWNER FIRST: waiting on the owner, then working, then sessions
 * with an open alert, then unconfirmed, then idle. `Array.prototype.sort` is stable per the
 * ECMAScript spec, so equal-priority rows keep their previous relative order — that is what
 * stops the list from reshuffling under the operator's cursor on every 2 s poll. The
 * tiebreakers are session KEY, never a mutable label, for the same reason.
 */
export function orderSessions(sessions: SessionCard[]): SessionCard[] {
  const rank = (card: SessionCard) => {
    const status = statusOf(card);
    if (status === "waiting_owner" || status === "waiting_terminal" || owedOf(card) > 0) return 0;
    if (status === "working" || status === "queued") return 1;
    if (alertsOf(card).length > 0) return 2;
    if (status === "unknown") return 3;
    return 4;
  };
  return [...sessions].sort((a, b) => {
    const diff = rank(a) - rank(b);
    if (diff !== 0) return diff;
    return a.identity.key < b.identity.key ? -1 : a.identity.key > b.identity.key ? 1 : 0;
  });
}

interface Props {
  fleet: FleetSnapshot | null;
  selected: string | null;
  onSelect: (key: string) => void;
}

export default function FleetList({ fleet, selected, onSelect }: Props) {
  if (!fleet) {
    return <p className="unknown">Loading…</p>;
  }
  return (
    <>
      {fleet.sessions.length === 0 && <p>{fleet.tmux_state === "ok" ? "No live Forge sessions." : "Fleet unknown — tmux could not be queried."}</p>}
      {orderSessions(fleet.sessions).map((card) => {
        const status = statusOf(card);
        const owed = owedOf(card);
        const alerts = alertsOf(card);
        const named = card.identity.label !== card.identity.name;
        return (
          <button
            key={card.identity.key}
            className={`session session-${status}`}
            aria-pressed={card.identity.key === selected}
            title={`${card.identity.root} · tmux session ${card.identity.session_id}`}
            onClick={() => onSelect(card.identity.key)}
          >
            <div className="name">
              <span className={`heat heat-${status}`} aria-hidden="true" />
              <span className="session-name">{card.identity.name}</span>
              {owed > 0 && <span className="attention">{owed} to answer</span>}
            </div>
            <div className={`state state-${status}`}>
              <span className="state-word">{STATUS_WORD[status]}</span>
              {status === "unknown" && card.status_text && (
                <span className="state-age"> · {card.status_text.replace(/\.$/, "")}</span>
              )}
              {card.last_update_age && <span className="state-age"> · last reply {card.last_update_age}</span>}
            </div>
            <div className="slug">
              {card.stage.active_pipeline ?? <span className="quiet">No pipeline running</span>}
              {card.stage.session_pending_stage && (
                <span className="stage-chip">{card.stage.session_pending_stage}</span>
              )}
            </div>
            {card.objective_excerpt && <p className="objective">{card.objective_excerpt}</p>}
            {alerts.length > 0 && (
              <div className="alerts" title={alerts.map((a) => `${a.condition}: ${a.msg}`).join("\n")}>
                {alerts.length === 1 ? "1 open alert" : `${alerts.length} open alerts`}
                <span className="alert-what"> · {alerts[0]!.condition.toLowerCase().replace(/-/g, " ")}</span>
              </div>
            )}
            {(named || card.partial_startup) && (
              <div className="meta">
                {named && card.identity.label}
                {named && card.identity.label_source === "root_basename" && card.identity.repo_alias && (
                  <> · repo: {card.identity.repo_alias}</>
                )}
                {card.partial_startup && <span className="stale"> · partial startup</span>}
              </div>
            )}
          </button>
        );
      })}
      {fleet.root_notices.map((notice) => (
        <div key={notice.root} className="session" aria-disabled="true">
          <div className="name stale">{notice.label} (project evidence)</div>
          <div className="meta">{notice.detail}</div>
        </div>
      ))}
    </>
  );
}