import { Fragment, useMemo, useRef, useState, useEffect } from "react";
import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { ApiProblem, getTranscript } from "../api";
import type {
  AwaitingOwner, OrchestratorView, SessionDetailView, StageFacts, TranscriptMessage, TranscriptPage,
} from "../types";
import { AskCards, TERMINAL_REQUIRED } from "./ActionCards";
import RichText from "./RichText";
import { findAskingMessage, isPaneZeroDialog, summaryCells, workerNotices } from "../session";
import { relativeAge } from "../text";
import { useStickToBottom } from "../hooks/useStickToBottom";

const STATE_LABEL: Record<OrchestratorView["summary"]["state"], string> = {
  queued: "Queued",
  working: "Working",
  waiting_work: "Waiting on background work",
  waiting_owner: "Waiting for you",
  waiting_terminal: "Waiting for you in the terminal",
  idle: "Idle",
  unknown: "Status unconfirmed",
};

function elapsed(since: string | null, now: string): string | null {
  if (!since) return null;
  const start = Date.parse(since);
  const end = Date.parse(now);
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return null;
  const seconds = Math.floor((end - start) / 1000);
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  return minutes < 60 ? `${minutes}m` : `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

/** One live status line. Tool, agent, command and worker activity never create transcript rows. */
export function StageLine({ view, stage, generatedAt }: {
  view: OrchestratorView | null | undefined; stage: StageFacts; generatedAt?: string;
}) {
  if (!view) return <p className="stage-line unknown">Orchestrator status unavailable for this session.</p>;
  const s = view.summary;
  const live = s.live;
  const idleDetail = s.state === "idle" && /not tracked|returned, not yet picked up/i.test(live.line);
  // F-029 (regression): without real hook/pane evidence (no live record, or a live record that
  // only carries the generic placeholder), `live.line` is just the fallback line this view itself
  // computed — never prefer it over a worker/stage's own progress text when one exists.
  const genericLive = (live.observed_by === "none" || live.observed_by === "records")
    && (live.kind === "model" || live.kind === "none");
  // F-034: a generic live line that nonetheless carries the accepted-limit detail (idleDetail)
  // must still be shown, even when a stage progress text also exists to compete with it (C6).
  const preferProgress = genericLive && Boolean(s.progress) && !idleDetail;
  const liveState = (s.state === "working" || s.state === "waiting_work"
    || (s.state === "unknown" && live.unknown_reason !== null) || idleDetail) && !preferProgress;
  const liveLine = idleDetail
    ? live.line.replace(/^Idle(?: · last turn complete)?\.?\s*·?\s*/i, "")
    : live.line;
  const source = s.progress ? /\s*\(([^()]+)\)\s*$/.exec(s.progress.text) : null;
  const progress = s.progress ? s.progress.text.replace(/\s*\([^()]+\)\s*$/, "") : null;
  const duration = generatedAt ? elapsed(live.since, generatedAt) : null;
  // F-009: `waiting_owner` never takes the liveState branch, so the background-task note the
  // fleet card already carries in this same `live.line` was silently dropped here.
  const waitingBgNote = s.state === "waiting_owner" ? /· (\d+ background tasks? still running)(?=\.?$)/.exec(live.line) : null;
  // The activity line: the same facts and qualifiers as before, now on their own wrapping line.
  const parts: ReactNode[] = [];
  if (liveState) parts.push(<span key="live">{liveLine}{duration ? ` · ${duration}` : ""}</span>);
  else {
    if (progress) parts.push(<span key="progress" title={source ? `Source: ${source[1]}` : undefined}>{progress}</span>);
    if (s.progress && !s.progress.fresh) parts.push(<span key="fresh">not recently confirmed</span>);
    if (waitingBgNote) parts.push(<span key="bg">{waitingBgNote[1]}</span>);
  }
  if (s.evidence !== "exact") {
    parts.push(<span key="evidence">{s.evidence === "legacy" ? "limited evidence (legacy records)" : "no orchestrator turn recorded yet"}</span>);
  }
  if (view.collection === "stale") parts.push(<span key="stale">collection deferred; showing the last good view</span>);
  return (
    <div className={`stage-line stage-${s.state}`}>
      <p className="fi-stage">
        <strong className="stage-state">{STATE_LABEL[s.state]}</strong>
        {stage.session_pending_stage && <span className="fi-meta stage-pending">{stage.session_pending_stage}</span>}
      </p>
      {parts.length > 0 && (
        <p className="fi-detail-copy stage-activity">
          {parts.map((part, index) => <Fragment key={index}>{index > 0 && " · "}{part}</Fragment>)}
        </p>
      )}
    </div>
  );
}

/** Working on / Latest / Waiting on you (plan §3.4 item 3). The third cell never disappears. */
export function SummaryStrip({ detail }: { detail: SessionDetailView }) {
  const cells = summaryCells(detail);
  return (
    <div className="summary-strip">
      <div className="strip-cell">
        <span className="strip-label">Working on</span>
        <span className="strip-value strip-clamp" title={cells.working.title}>{cells.working.text}</span>
      </div>
      <div className="strip-cell">
        <span className="strip-label">Latest{cells.latest.age && <span className="strip-age"> · {cells.latest.age}</span>}</span>
        <span className="strip-value strip-clamp">{cells.latest.text}</span>
        {cells.latest.note && <span className="strip-note">{cells.latest.note}</span>}
      </div>
      <div className="strip-cell">
        <span className={cells.waiting.active ? "strip-label strip-warn" : "strip-label"}>Waiting on you</span>
        <span className={cells.waiting.active ? "strip-value strip-clamp" : "strip-value strip-muted"}>
          {cells.waiting.text}{cells.waiting.more > 0 && <span className="strip-more"> +{cells.waiting.more} more</span>}
        </span>
      </div>
    </div>
  );
}

function boardTerminal(detail: SessionDetailView): AwaitingOwner[] {
  return detail.board_items.filter((row) => TERMINAL_REQUIRED.has(row.condition)).map((row): AwaitingOwner => ({
    kind: "terminal", text: row.msg, pane_label: null, question: null, options: [],
    question_count: null, tool_name: null, command: null, ask_key: null, evidence: "board",
    detail: "An ordinary message to pane 0 is still available below, but it is not modal approval.",
  }));
}

function TerminalBlock({ item, name }: { item: AwaitingOwner; name: string }) {
  return (
    <div className="open-item terminal-required">
      <p className="open-meta">Answer in the terminal{item.pane_label ? ` · ${item.pane_label}` : ""}</p>
      {item.question && <p className="open-text">{item.question}</p>}
      <p>{item.text}</p>
      {item.question && item.question_count !== null && item.question_count > 1 && (
        <p className="provenance">Question 1 of {item.question_count}</p>
      )}
      {item.options.length > 0 && <ul className="feed">{item.options.map((o) => <li key={o}>{o}</li>)}</ul>}
      {item.command && <p className="provenance">{item.tool_name}: {item.command}</p>}
      <p className="provenance">
        This is a native permission or trust selector in the pane, not a Forge ask. It cannot be
        answered from the browser. Attach to {name} in tmux and answer it there. {item.detail}
      </p>
    </div>
  );
}

/** What is still open, after the last message (plan §3.4 item 5). Render-only, no inputs.
 * `matched` holds the conversational questions already marked in place in the transcript. */
export function OpenItems({ detail, matched }: { detail: SessionDetailView; matched: Set<AwaitingOwner> }) {
  const items = detail.orchestrator?.summary.awaiting_owner;
  const dialogs = items ? items.filter(isPaneZeroDialog) : boardTerminal(detail);
  const questions = (items ?? []).filter((item) => item.kind === "message" && !matched.has(item));
  const notices = workerNotices(detail);
  return (
    <div className="open-items">
      {dialogs.map((item, n) => <TerminalBlock key={`t${n}${item.text}`} item={item} name={detail.identity.name} />)}
      {questions.map((item, n) => (
        <div className="open-item asking" key={`m${n}`}>
          <p className="open-meta">Orchestrator is asking</p>
          <div className="open-text"><RichText text={item.question ?? item.text} /></div>
        </div>
      ))}
      {notices.map((item, n) => {
        const heading = `A worker (${item.pane_label ?? "another pane"}) is waiting for terminal permission.`;
        return <div className="open-item worker-notice" key={`w${n}${item.text}`}>
          <p className="open-meta">{heading}</p>
          {item.text && item.text !== heading && <p>{item.text}</p>}
          <p className="provenance">It never means the orchestrator is waiting. {item.detail}</p>
        </div>;
      })}
    </div>
  );
}

export function QuestionTray({ detail, onAnswer, onDismiss, busy, mutationsEnabled }: {
  detail: SessionDetailView;
  onAnswer: (key: string | undefined) => void;
  onDismiss: Parameters<typeof AskCards>[0]["onDismiss"];
  busy: boolean;
  mutationsEnabled: boolean;
}) {
  const asks = detail.asks.filter((ask) => ask.actionable);
  if (asks.length === 0) return null;
  return <div className="question-tray"><AskCards asks={asks} onAnswer={onAnswer}
    onDismiss={onDismiss} busy={busy} mutationsEnabled={mutationsEnabled} /></div>;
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

function MessageItem({ m, now, asking }: { m: TranscriptMessage; now: string; asking: boolean }) {
  const age = relativeAge(m.occurred_at, now);
  const firstLine = m.text.split(/\r?\n/, 1)[0] || "Intermediate update";
  return (
    <li className={`message message-${m.role}${asking ? " asking" : ""}${m.kind === "interim" ? " message-interim" : ""}`}>
      <div className="message-head">
        <span className={asking ? "speaker open-meta" : "speaker"}>{asking ? "Orchestrator is asking" : speaker(m)}</span>
        {" "}
        <span className="message-meta" title={m.occurred_at ?? undefined}>
          {age ?? "time unknown"}{m.time_uncertain ? " (approximate)" : ""}
          {m.delivery ? ` · ${DELIVERY_LABEL[m.delivery]}` : ""}
          {m.identity === "limited" ? " · limited identity evidence" : ""}
          {m.turn_state === "working" ? " · in progress" : ""}
          {m.turn_state === "incomplete" && m.role === "owner" ? " · turn did not complete cleanly" : ""}
        </span>
      </div>
      {m.text && m.kind === "interim" ? (
        <details className="interim">
          <summary>{firstLine}</summary>
          <div className="interim-body"><RichText text={m.text} /></div>
        </details>
      ) : m.text ? <div className={`bubble bubble-${m.role}`}><RichText text={m.text} /></div> : null}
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

/** The conversation, always mounted for the selected session (hidden, not unmounted, while Details
 * is open). Keyed by session + transcript revision so a bare 2 s poll never refetches; earlier
 * pages are kept across revisions. Open items follow the last message. */
export function TranscriptPanel({ detail, hidden = false }: { detail: SessionDetailView; hidden?: boolean }) {
  const sessionKey = detail.identity.key;
  const view = detail.orchestrator;
  const revision = view?.transcript_revision ?? "none";
  const newest = useQuery({
    queryKey: ["transcript", sessionKey, revision],
    queryFn: () => getTranscript(sessionKey),
    placeholderData: (previous) => previous,
    staleTime: Infinity, refetchInterval: false, refetchOnWindowFocus: false, retry: false,
  });
  const [older, setOlder] = useState<TranscriptMessage[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [hasOlder, setHasOlder] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const alive = useRef(true);
  const loadedOlder = useRef(false);
  const scroller = useRef<HTMLDivElement | null>(null);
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
        setNote("Earlier messages unavailable right now.");
      }
    } finally { if (alive.current) setLoading(false); }
  };
  const page = newest.data;
  const messages = merge(older, page?.messages ?? []);
  useStickToBottom(scroller, messages[0]?.message_id, messages[messages.length - 1]?.message_id, hidden);
  // A conversational question is marked on the message that asked it (F6); else a trailing block.
  const { askingIds, matched } = useMemo(() => {
    const ids = new Set<string>();
    const found = new Set<AwaitingOwner>();
    if (page) {
      for (const item of view?.summary.awaiting_owner ?? []) {
        const id = findAskingMessage(messages, item);
        if (id) { ids.add(id); found.add(item); }
      }
    }
    return { askingIds: ids, matched: found };
  }, [page, messages, view]);
  const coverage = page?.coverage ?? view?.transcript_coverage ?? "loading";
  return (
    <div className="conversation" ref={scroller} hidden={hidden}>
      <div className="conversation-col">
        <h3 className="transcript-title">{coverage === "complete" ? "Transcript" : "Retained transcript"}</h3>
        <p className="provenance">{(page?.coverage_note ?? view?.transcript_coverage_note ?? "Still loading retained history.").replace(/^Retained transcript:\s*/i, "")}</p>
        {newest.isError && <p className="stale">Transcript unavailable right now.</p>}
        {hasOlder && (
          <div className="actions"><button disabled={loading} onClick={() => { void loadOlder(); }}>Show earlier messages</button></div>
        )}
        {note && <p className="stale">{note}</p>}
        {messages.length === 0 && page && <p className="empty-note">No messages recorded yet.</p>}
        <ol className="transcript-list">
          {messages.map((m) => <MessageItem key={m.message_id} m={m} now={detail.generated_at} asking={askingIds.has(m.message_id)} />)}
        </ol>
        {view && view.summary.live.conversation !== "current" && (
          <p className="conversation-freshness">
            {view.summary.live.conversation_note || "Turn in progress"}
            {view.summary.live.text_as_of
              ? ` · messages shown as of ${new Date(view.summary.live.text_as_of).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`
              : ""}
          </p>
        )}
        <OpenItems detail={detail} matched={matched} />
      </div>
    </div>
  );
}
