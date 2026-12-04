import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { ApiProblem, getTranscript } from "../api";
import type { ActionBody } from "../api";
import type {
  AwaitingOwner, OrchestratorView, SessionDetailView, TranscriptMessage, TranscriptPage,
} from "../types";
import { AskCards, TERMINAL_REQUIRED } from "./ActionCards";
import type { ActionDrafts } from "./ActionCards";
import RichText from "./RichText";

type OnAction = (action: string, body: Omit<ActionBody, "request_id" | "revision">) => void;

const STATE_LABEL: Record<OrchestratorView["summary"]["state"], string> = {
  queued: "Queued",
  working: "Working",
  waiting_owner: "Waiting for you",
  waiting_terminal: "Waiting for you in the terminal",
  idle: "Idle",
  unknown: "Status unconfirmed",
};

function when(at: string | null): string {
  if (!at) return "time unknown";
  const d = new Date(at);
  return Number.isNaN(d.getTime()) ? at : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/** What the orchestrator is doing right now. Every string is a React text node (never HTML). */
export function StatusBanner({ view }: { view: OrchestratorView | null | undefined }) {
  if (!view) return <p className="unknown">Orchestrator status unavailable for this session.</p>;
  const s = view.summary;
  // The activity sentence sometimes only restates the state; say it once.
  const said = s.activity.trim().replace(/\.$/, "").toLowerCase();
  const label = STATE_LABEL[s.state].toLowerCase();
  const repeats = said === label || said === `${label} on your request` || said === s.progress?.text.toLowerCase();
  // "Idle · last turn complete." under a heading that already says Idle: keep only the news.
  const rest = said.startsWith(label) ? s.activity.trim().slice(label.length).replace(/^[\s·:—–-]+/, "") : "";
  const activity = rest ? rest[0]!.toUpperCase() + rest.slice(1) : s.activity;
  // "(context file)" names where the fact was read; it stays available on hover.
  const source = s.progress ? /\s*\(([^()]+)\)\s*$/.exec(s.progress.text) : null;
  const progress = s.progress ? s.progress.text.replace(/\s*\([^()]+\)\s*$/, "") : null;
  return (
    <div className={`status status-${s.state}`}>
      <span className="status-dot" aria-hidden="true" />
      <div className="status-text">
        <p className="status-label"><strong>{STATE_LABEL[s.state]}</strong></p>
        {!repeats && <p className="status-activity">{activity}</p>}
        {progress && (
          <p className="pipeline" title={source ? `Source: ${source[1]}` : undefined}>
            <span className="provenance">Pipeline </span>{progress}
            {!s.progress!.fresh && <span className="stale"> · not recently confirmed</span>}
          </p>
        )}
        {view.collection === "stale" && (
          <p className="stale">Collection budget deferred this session; showing the last good view.</p>
        )}
      </div>
    </div>
  );
}

/** The orchestrator's most recent word to the owner, plus where the pipeline stands. */
export function SummaryBody({ view }: { view: OrchestratorView | null | undefined }) {
  if (!view) return null;
  const s = view.summary;
  return (
    <>
      {s.latest_update && (
        <section className="latest-update">
          <h4>{s.latest_update.predates_open_turn ? "Last reply" : "Latest update"}
            {s.latest_update.age && <span className="age">{s.latest_update.age}</span>}
            {s.latest_update.predates_open_turn && (
              <span className="age">sent before the work now in progress</span>
            )}
          </h4>
          <div className="bubble bubble-orchestrator"><RichText text={s.latest_update.text} /></div>
          {s.latest_update.text_state !== "full" && (
            <p className="provenance">Excerpt — the full message is in the Transcript.</p>
          )}
          {s.latest_update.legacy && (
            <p className="provenance">Recovered from a legacy reply record; turn pairing is uncertain.</p>
          )}
        </section>
      )}
      {s.evidence !== "exact" && (
        <p className="provenance">
          {s.evidence === "legacy"
            ? "Limited evidence: no exact turn records for this session yet; using legacy records."
            : "No orchestrator turn has been recorded for this session yet."}
        </p>
      )}
    </>
  );
}

/** Status and latest update together (the Summary tab without its obligations). */
export function SummaryPanel({ view }: { view: OrchestratorView | null | undefined }) {
  return (
    <div className="orch-summary">
      <StatusBanner view={view} />
      <SummaryBody view={view} />
    </div>
  );
}

function TerminalNotice({ item, name }: { item: AwaitingOwner; name: string }) {
  return (
    <div className="card needs-you terminal-required">
      <h3>Terminal required{item.pane_label ? ` · ${item.pane_label}` : ""}</h3>
      <p>{item.text}</p>
      {item.question && item.question_count !== null && item.question_count > 1 && (
        <p className="provenance">Question 1 of {item.question_count}</p>
      )}
      {item.options.length > 0 && (
        <ul className="feed">{item.options.map((o) => <li key={o}>{o}</li>)}</ul>
      )}
      {item.command && <p className="provenance">{item.tool_name}: {item.command}</p>}
      <p className="provenance">
        This is a native permission or trust selector in the pane, not a Forge ask. It cannot be
        answered from the browser and no answer control is offered. Attach to {name} in tmux.
        Answer in the terminal. {item.detail}
      </p>
    </div>
  );
}

/** Every simultaneous obligation: terminal dialogs (pane 0 exact/limited, worker notices),
 * conversational questions (answered with the composer) and structured asks. */
export function Obligations({ detail, drafts, disabled, onAction, outcome }: {
  detail: SessionDetailView; drafts: ActionDrafts; disabled: boolean; onAction: OnAction;
  outcome?: ReactNode;
}) {
  const items = detail.orchestrator?.summary.awaiting_owner;
  const terminal = items
    ? items.filter((i) => i.kind === "terminal")
    : detail.board_items.filter((row) => TERMINAL_REQUIRED.has(row.condition)).map((row): AwaitingOwner => ({
        kind: "terminal", text: row.msg, pane_label: null, question: null, options: [],
        question_count: null, tool_name: null, command: null, ask_key: null, evidence: "board",
        detail: "An ordinary message to pane 0 is still available below, but it is not modal approval.",
      }));
  const messages = (items ?? []).filter((i) => i.kind === "message");
  return (
    <>
      {terminal.map((item, n) => <TerminalNotice key={`t${n}${item.text}`} item={item} name={detail.identity.name} />)}
      {messages.map((item, n) => (
        <div className="card needs-you" key={`m${n}`}>
          <h3>{item.text}</h3>
          {item.question && <div className="bubble bubble-orchestrator"><RichText text={item.question} /></div>}
          <p className="provenance">{item.detail}</p>
        </div>
      ))}
      <AskCards detail={detail} drafts={drafts} disabled={disabled} onAction={onAction} />
      {outcome}
    </>
  );
}

function speaker(m: TranscriptMessage): string {
  if (m.role === "owner") return "You";
  if (m.role === "orchestrator") return "Orchestrator";
  return m.sender_label ?? "Sender";
}

const DELIVERY_LABEL: Record<string, string> = {
  accepted: "received by the orchestrator",
  queued: "queued · not yet received",
  unconfirmed: "delivery unconfirmed",
  failed: "delivery failed",
};

function MessageItem({ m }: { m: TranscriptMessage }) {
  return (
    <li className={`message message-${m.role}`}>
      <div className="message-head">
        <strong className="speaker">{speaker(m)}</strong>{" "}
        <span className="provenance">
          {when(m.occurred_at)}{m.time_uncertain ? " (approximate)" : ""}
          {m.delivery ? ` · ${DELIVERY_LABEL[m.delivery]}` : ""}
          {m.identity === "limited" ? " · limited identity evidence" : ""}
          {m.turn_state === "working" ? " · in progress" : ""}
          {m.turn_state === "incomplete" && m.role === "owner" ? " · turn did not complete cleanly" : ""}
        </span>
      </div>
      {m.text ? <div className={`bubble bubble-${m.role}`}><RichText text={m.text} /></div> : null}
      {m.text_state === "truncated" && <p className="provenance">Clipped to 64 KiB; the remainder was not retained.</p>}
      {m.text_state === "snippet" && <p className="provenance">Only a short snippet was recorded.</p>}
      {m.text_state === "unavailable" && <p className="stale">Message text unavailable.</p>}
      {m.text_state === "unknown" && <p className="provenance">Truncation unknown (legacy record).</p>}
      {m.association === "unresolved" && (
        <p className="provenance">Could not be paired with a specific message; shown where it was recorded.</p>
      )}
      {m.association === "legacy" && m.role === "orchestrator" && (
        <p className="provenance">Reconstructed from a legacy reply record.</p>
      )}
    </li>
  );
}

function merge(a: TranscriptMessage[], b: TranscriptMessage[]): TranscriptMessage[] {
  const byId = new Map<string, TranscriptMessage>();
  for (const m of [...a, ...b]) byId.set(m.message_id, m);
  return [...byId.values()].sort((x, y) => (x.sort_key < y.sort_key ? -1 : x.sort_key > y.sort_key ? 1 : 0));
}

/** Fetched ONLY while this tab is shown (the component is mounted only then), keyed by session +
 * transcript revision so a bare 2 s poll never refetches. Older pages are kept across revisions. */
export function TranscriptPanel({ sessionKey, view }: { sessionKey: string; view: OrchestratorView | null | undefined }) {
  const revision = view?.transcript_revision ?? "none";
  const newest = useQuery({
    queryKey: ["transcript", sessionKey, revision],
    queryFn: () => getTranscript(sessionKey),
    staleTime: Infinity, refetchInterval: false, refetchOnWindowFocus: false, retry: false,
  });
  const [older, setOlder] = useState<TranscriptMessage[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [hasOlder, setHasOlder] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const alive = useRef(true);
  const loadedOlder = useRef(false);
  const end = useRef<HTMLDivElement | null>(null);
  const newestId = newest.data?.messages[newest.data.messages.length - 1]?.message_id;
  // Open at the newest message, and follow new ones as they arrive.
  useEffect(() => { end.current?.scrollIntoView?.({ block: "end" }); }, [newestId]);
  useEffect(() => () => { alive.current = false; }, []);
  useEffect(() => {
    if (!newest.data) return;
    if (!loadedOlder.current) { setCursor(newest.data.older_cursor); setHasOlder(newest.data.has_older); }
  }, [newest.data]);
  const loadOlder = async () => {
    if (!cursor || loading) return;
    setLoading(true);
    try {
      const page: TranscriptPage = await getTranscript(sessionKey, cursor);
      // Late response after unmount: discard. A session switch remounts SessionDetail (it is
      // keyed by session), so `alive` covers it.
      if (!alive.current) return;
      loadedOlder.current = true;
      setOlder((old) => merge(old, page.messages));
      setCursor(page.older_cursor); setHasOlder(page.has_older); setNote(null);
    } catch (e) {
      if (!alive.current) return;
      if (e instanceof ApiProblem && e.problem.code === "cursor_invalid") {
        loadedOlder.current = false; setOlder([]);
        setCursor(newest.data?.older_cursor ?? null); setHasOlder(Boolean(newest.data?.has_older));
        setNote("History changed or the server restarted; reloaded from the newest page.");
        void newest.refetch();
      } else {
        setNote("Older messages unavailable right now.");
      }
    } finally { if (alive.current) setLoading(false); }
  };
  const page = newest.data;
  const messages = merge(older, page?.messages ?? []);
  const coverage = page?.coverage ?? view?.transcript_coverage ?? "loading";
  return (
    <div className="transcript">
      <h3 className="transcript-title">{coverage === "complete" ? "Transcript" : "Retained transcript"}</h3>
      <p className="provenance">{(page?.coverage_note ?? view?.transcript_coverage_note ?? "Still loading retained history.").replace(/^Retained transcript:\s*/i, "")}</p>
      {newest.isError && <p className="stale">Transcript unavailable right now.</p>}
      {hasOlder && (
        <div className="actions"><button disabled={loading} onClick={() => { void loadOlder(); }}>Load older</button></div>
      )}
      {note && <p className="stale">{note}</p>}
      {messages.length === 0 && page && <p className="empty-note">No messages recorded yet.</p>}
      <ol className="transcript-list">{messages.map((m) => <MessageItem key={m.message_id} m={m} />)}</ol>
      <div ref={end} />
    </div>
  );
}
