import { Fragment, useId, useMemo, useRef, useState, useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiProblem, getTranscript } from "../api";
import type {
  AwaitingOwner, FleetSnapshot, OperationReceipt, SessionDetailView, TranscriptMessage, TranscriptPage,
} from "../types";
import { TERMINAL_REQUIRED } from "./ActionCards";
import Icon from "./Icon";
import type { IconName } from "./Icon";
import RichText from "./RichText";
import { sessionLinks } from "../links";
import type { RichLinks } from "../links";
import { findAskingMessage, isPaneZeroDialog, workerNotices } from "../session";
import { activitySignals, announcement, STATE_LABEL, THINKING_LABEL } from "../activity";
import type { ActivityPart, ActivityState } from "../activity";
import { relativeAge } from "../text";
import { useStickToBottom } from "../hooks/useStickToBottom";

const STATE_ICON: Record<ActivityState, IconName> = {
  queued: "list-ordered",
  working: "activity",
  waiting_work: "clock-3",
  waiting_owner: "message-square",
  waiting_terminal: "terminal",
  idle: "circle-pause",
  unknown: "circle-help",
};

/** Three dots that pulse in turn: the orchestrator is thinking. Decorative; the label says so. */
function ThinkingDots() {
  return <span className="thinking-dots" aria-hidden="true"><i /><i /><i /></span>;
}

/** Three still dots: real work (a tool, agent or worker-stage wait) is running. Never animates,
 * so Working never reads like Thinking (see styles.css's Thinking comment). Decorative. */
function WorkingDots() {
  return <span className="working-dots" aria-hidden="true"><i /><i /><i /></span>;
}

/** The same activity text the banner shows, without its per-part title tooltips (not needed in
 * the thread, where the row is already next to the message it followed). */
function activityText(parts: ActivityPart[]): string {
  return parts.map((part) => part.text).join(" · ");
}

/** The compact activity line and its full readout share one set of signals. */
export function ActivityBanner({ detail, now, open = false, onOpenChange }: {
  detail: SessionDetailView; now?: string; open?: boolean; onOpenChange?: (open: boolean) => void;
}) {
  const id = useId();
  const a = activitySignals(detail, detail.orchestrator ? [] : boardTerminal(detail), now ?? null);
  const owed = a.needs.kind === "terminal" || a.needs.kind === "ask" || a.needs.kind === "message";
  const evidence = [...a.evidence, ...(a.observed ? [a.observed] : [])];
  const nowLine = a.activity.map((part, index) => (
    <Fragment key={part.key}>{index > 0 && " · "}<span title={part.title}>{part.text}</span></Fragment>
  ));
  return (
    <>
      <button type="button" className={`activity-banner readout-toggle activity-${a.tone}`}
        aria-label={`Orchestrator activity · ${a.label}${a.thinkingFor ? ` · ${a.thinkingFor}` : ""}`}
        aria-controls={id} aria-expanded={open} onClick={() => onOpenChange?.(!open)}
        data-state={a.state} data-stale={a.stale || undefined} data-thinking={a.thinking || undefined}>
        <span className="activity-orb">
          {a.thinking ? <ThinkingDots /> : <Icon name={a.stale ? "clock-3" : STATE_ICON[a.state]} />}
        </span>
        <strong className="activity-label">{a.label}</strong>
        {a.thinkingFor && <span className="activity-duration">· {a.thinkingFor}</span>}
        {!open && !a.thinking && (a.state === "working" || a.state === "waiting_work" || a.idleDetail)
          && <span className="activity-preview">{nowLine}</span>}
        <Icon name="chevron-down" className="readout-chevron" />
      </button>
      {a.completed.stage && (
        <span className="activity-recent" data-complete={!a.completed.outcome || undefined}>
          <Icon name={a.completed.outcome ? "minus" : "circle-check"} />
          <span>Last · {a.completed.text}</span>
        </span>
      )}
      {owed && (
        <span className="activity-owed">
          {a.needs.kind === "terminal" ? "Terminal input" : "Needs you"}{a.needs.more > 0 && ` · +${a.needs.more}`}
        </span>
      )}
      <section className={`activity-detail readout-panel activity-${a.tone}`} id={id}
        aria-label="Orchestrator activity" hidden={!open} tabIndex={open ? 0 : undefined}>
        <h4 className="activity-title">Orchestrator activity</h4>
        {a.pendingStage && <p className="activity-pending">{a.pendingStage}</p>}
        <p className="activity-now">{nowLine}</p>
        {evidence.length > 0 && (
          <p className={a.stale ? "activity-evidence activity-stale" : "activity-evidence"}>
            {a.stale && <Icon name="clock-3" />}<span>{evidence.join(" · ")}</span>
          </p>
        )}
        <div className="activity-foot">
          <div className={a.completed.stage && !a.completed.outcome ? "activity-aux activity-completed is-complete" : "activity-aux activity-completed"}>
            <Icon name={a.completed.stage ? "circle-check" : "minus"} />
            <div>
              <p className="activity-aux-label">Last completed</p>
              <p className="activity-aux-value">{a.completed.text}</p>
            </div>
          </div>
          <div className={owed ? "activity-aux activity-needs is-needed" : "activity-aux activity-needs"}>
            <Icon name={!owed ? "minus" : a.needs.kind === "terminal" ? "terminal" : "message-square"} />
            <div>
              <p className="activity-aux-label">Needs you</p>
              <p className="activity-aux-value">
                {owed && a.needs.lastKnown ? "Last known: " : ""}{a.needs.text}
                {a.needs.more > 0 && <span className="activity-more"> +{a.needs.more} more</span>}
              </p>
              {a.needs.route && <p className="activity-route">{a.needs.route}</p>}
            </div>
          </div>
        </div>
      </section>
      <p className="fi-sr-only" role="status" aria-atomic="true">{announcement(a)}</p>
    </>
  );
}

function boardTerminal(detail: SessionDetailView): AwaitingOwner[] {
  return detail.board_items.filter((row) => TERMINAL_REQUIRED.has(row.condition)).map((row): AwaitingOwner => ({
    kind: "terminal", text: row.msg, pane_label: null, question: null, options: [],
    question_count: null, tool_name: null, command: null, ask_key: null,
    answerable: false, dialog_id: null, evidence: "board",
    detail: "An ordinary message to pane 0 is still available below, but it is not modal approval.",
  }));
}

/** The shape App/SessionDetail's action pipeline hands down; see SessionDetail.Outcome. Kept
 * structural (not imported) to avoid a cycle, since SessionDetail already imports this module. */
export type TerminalAnswerAction = (action: "answer-terminal", body: { dialog_id: string; option_index: number }) => void;
interface TerminalAnswerOutcome { action: string; receipt?: OperationReceipt; error?: string }

//: SHOULD-FIX 2(b) — a wrong keystroke-sequence guess must not look like success forever: if
//: the terminal has not visibly confirmed (the dialog's record is still the SAME one) after
//: about two polls, re-enable the buttons rather than trusting a bare "delivered" receipt.
const SENT_CONFIRM_TIMEOUT_MS = 5000;

function TerminalBlock({ item, name, onAnswer, busy, outcome, mutationsEnabled }: {
  item: AwaitingOwner; name: string;
  onAnswer?: TerminalAnswerAction; busy?: boolean; outcome?: TerminalAnswerOutcome | null;
  mutationsEnabled?: boolean;
}) {
  const [picked, setPicked] = useState<number | null>(null);
  const [resolved, setResolved] = useState<"sent" | "refused" | null>(null);
  const matching = outcome && outcome.action === "answer-terminal" ? outcome : null;
  useEffect(() => {
    if (busy || picked === null || resolved !== null || !matching) return;
    setResolved(matching.receipt?.components.delivered === true ? "sent" : "refused");
  }, [busy, picked, resolved, matching]);
  useEffect(() => {
    if (resolved !== "sent") return;
    const timer = setTimeout(() => { setResolved(null); setPicked(null); }, SENT_CONFIRM_TIMEOUT_MS);
    return () => clearTimeout(timer);
  }, [resolved]);
  const disabled = Boolean(busy) || resolved === "sent" || mutationsEnabled === false;
  const choose = (n: number) => {
    if (!onAnswer || !item.dialog_id || disabled) return;
    setPicked(n); setResolved(null);
    onAnswer("answer-terminal", { dialog_id: item.dialog_id, option_index: n });
  };
  const showButtons = item.answerable && Boolean(item.dialog_id) && Boolean(onAnswer);
  return (
    <div className="open-item terminal-required" data-thread-anchor="">
      <p className="open-meta">Answer in the terminal{item.pane_label ? ` · ${item.pane_label}` : ""}</p>
      {item.question && <p className="open-text">{item.question}</p>}
      <p>{item.text}</p>
      {item.question && item.question_count !== null && item.question_count > 1 && (
        <p className="provenance">Question 1 of {item.question_count}</p>
      )}
      {item.options.length > 0 && (showButtons ? (
        <ul className="feed">
          {item.options.map((o, i) => (
            <li key={o}>
              <button type="button" className="fi-btn" disabled={disabled} onClick={() => choose(i + 1)}>{o}</button>
            </li>
          ))}
        </ul>
      ) : (
        <ul className="feed">{item.options.map((o) => <li key={o}>{o}</li>)}</ul>
      ))}
      {showButtons && resolved === "sent" && picked !== null && (
        <p className="provenance">Sent option {picked} — waiting for the terminal to confirm.</p>
      )}
      {showButtons && resolved === "refused" && (
        <p role="alert">{matching?.error ?? matching?.receipt?.summary ?? "The option was not sent."}</p>
      )}
      {item.command && <p className="provenance">{item.tool_name}: {item.command}</p>}
      <p className="provenance">
        {showButtons
          ? <>This is a native permission or trust selector in the pane, not a Forge ask. Pick an
              option above, or attach to {name} in tmux and answer it there. {item.detail}</>
          : <>This is a native permission or trust selector in the pane, not a Forge ask. It cannot be
              answered from the browser. Attach to {name} in tmux and answer it there. {item.detail}</>}
      </p>
    </div>
  );
}

/** What is still open, after the last message (plan §3.4 item 5). Render-only except for the
 * pane-0 answer buttons (command-center-terminal-answer-buttons). `matched` holds the
 * conversational questions already marked in place in the transcript. */
export function OpenItems({ detail, matched, onAnswer, busy, outcome, mutationsEnabled, links }: {
  detail: SessionDetailView; matched: Set<AwaitingOwner>;
  onAnswer?: TerminalAnswerAction; busy?: boolean; outcome?: TerminalAnswerOutcome | null;
  mutationsEnabled?: boolean;
  /** cc-clickable-links: the orchestrator's open question links like its messages. */
  links?: RichLinks;
}) {
  const items = detail.orchestrator?.summary.awaiting_owner;
  const dialogs = items ? items.filter(isPaneZeroDialog) : boardTerminal(detail);
  const questions = (items ?? []).filter((item) => item.kind === "message" && !matched.has(item));
  const notices = workerNotices(detail);
  return (
    <div className="open-items">
      {dialogs.map((item, n) => <TerminalBlock key={`t${n}${item.dialog_id ?? item.text}`} item={item}
        name={detail.identity.name} onAnswer={onAnswer} busy={busy} outcome={outcome}
        mutationsEnabled={mutationsEnabled} />)}
      {questions.map((item, n) => (
        <div className="open-item asking" data-thread-anchor="" key={`m${n}`}>
          <p className="open-meta">Orchestrator is asking</p>
          <div className="open-text"><RichText text={item.question ?? item.text} links={links} /></div>
        </div>
      ))}
      {notices.map((item, n) => {
        const heading = `A worker (${item.pane_label ?? "another pane"}) is waiting for terminal permission.`;
        return <div className="open-item worker-notice" data-thread-anchor="" key={`w${n}${item.text}`}>
          <p className="open-meta">{heading}</p>
          {item.text && item.text !== heading && <p>{item.text}</p>}
          <p className="provenance">It never means the orchestrator is waiting. {item.detail}</p>
        </div>;
      })}
    </div>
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

function MessageItem({ m, now, asking, links }: {
  m: TranscriptMessage; now: string; asking: boolean; links?: RichLinks;
}) {
  // C4: links are for the orchestrator's responses only — never the owner's or another
  // sender's text.
  const textLinks = m.role === "orchestrator" ? links : undefined;
  const age = relativeAge(m.occurred_at, now);
  const firstLine = m.text.split(/\r?\n/, 1)[0] || "Intermediate update";
  return (
    <li data-thread-anchor="" className={`message message-${m.role}${asking ? " asking" : ""}${m.kind === "interim" ? " message-interim" : ""}`}>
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
          <div className="interim-body"><RichText text={m.text} links={textLinks} /></div>
        </details>
      ) : m.text ? <div className={`bubble bubble-${m.role}`}><RichText text={m.text} links={textLinks} /></div> : null}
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
export function TranscriptPanel({ detail, hidden = false, onAnswer, busy, outcome, mutationsEnabled, now }: {
  detail: SessionDetailView; hidden?: boolean; now?: string;
  onAnswer?: TerminalAnswerAction; busy?: boolean; outcome?: TerminalAnswerOutcome | null;
  mutationsEnabled?: boolean;
}) {
  const sessionKey = detail.identity.key;
  const view = detail.orchestrator;
  const revision = view?.transcript_revision ?? "none";
  // cc-clickable-links: ONE cached, batched resolver per session for every message, so polling
  // and re-renders never re-ask (D5). A click carries the revision on screen and the server
  // instance from the fleet query App already polls, as every other action does (D4).
  const queryClient = useQueryClient();
  const shownRevision = useRef(detail.revision);
  shownRevision.current = detail.revision;
  const links = useMemo(() => sessionLinks(sessionKey, () => ({
    revision: shownRevision.current,
    serverInstance: queryClient.getQueryData<FleetSnapshot>(["fleet"])?.server_instance || null,  // null, never an empty string
  })), [sessionKey, queryClient]);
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
  // The thinking/working row sits after the last message, where the owner's own message just
  // landed. It counts as a new last item so an owner at the bottom is kept at the bottom when it
  // appears.
  const signals = activitySignals(detail, [], now ?? null);
  const lastId = messages[messages.length - 1]?.message_id;
  const liveRowKey = signals.thinking ? "thinking" : signals.workingRow ? "working" : null;
  useStickToBottom(scroller, messages[0]?.message_id,
    liveRowKey && lastId !== undefined ? `${lastId}:${liveRowKey}` : lastId, hidden);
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
          {messages.map((m) => <MessageItem key={m.message_id} m={m} now={detail.generated_at} asking={askingIds.has(m.message_id)}
            links={links} />)}
        </ol>
        {signals.thinking && (
          <div className="thinking-row" data-thread-anchor="">
            <p className="message-head"><span className="speaker">Orchestrator</span></p>
            <p className="thinking-bubble">
              <ThinkingDots />
              <span>{THINKING_LABEL}{signals.thinkingFor ? ` · ${signals.thinkingFor}` : ""}</span>
            </p>
          </div>
        )}
        {signals.workingRow && (
          <div className="working-row" data-thread-anchor="">
            <p className="message-head"><span className="speaker">Orchestrator</span></p>
            <p className="working-bubble">
              <WorkingDots />
              <strong>{STATE_LABEL.working}</strong>
              <span>{activityText(signals.activity)}</span>
            </p>
          </div>
        )}
        {view && view.summary.live.conversation !== "current" && (
          <p className="conversation-freshness">
            {view.summary.live.conversation_note || "Turn in progress"}
            {view.summary.live.text_as_of
              ? ` · messages shown as of ${new Date(view.summary.live.text_as_of).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`
              : ""}
          </p>
        )}
        <OpenItems detail={detail} matched={matched} onAnswer={onAnswer} busy={busy} outcome={outcome}
          mutationsEnabled={mutationsEnabled} links={links} />
      </div>
    </div>
  );
}
