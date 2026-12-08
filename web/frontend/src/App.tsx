import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ApiProblem, getFleet, getOperation, newRequestId, postAction, postSpawn } from "./api";
import type { ActionBody } from "./api";
import type { OperationReceipt } from "./types";
import Inbox from "./components/Inbox";
import SessionDetail from "./components/SessionDetail";
import SpawnForm from "./components/SpawnForm";
import ProjectsPanel from "./components/ProjectsPanel";
import { projectNames } from "./projects";
import { Receipt } from "./components/ActionCards";
import { useTheme } from "./hooks/useTheme";
import { useSessionDetails } from "./hooks/useSessionDetails";
import { loadTargets, saveTargets } from "./hooks/useReplyTarget";
import { buildInbox, defaultSelection, intentOpen, needCount, nextNeedsYou } from "./inbox";
import { loadShowTest, saveShowTest, testCount, visibleFleet } from "./visibility";

interface Intent {
  owner: string; ownerLabel?: string; action: string; body: ActionBody; instance: string;
  receipt?: OperationReceipt; error?: string; retry?: boolean; uncertain?: boolean;
  /** Composer sends only: which draft, at which edit revision, and whether it was cleared. */
  draftKey?: string; draftRevision?: number; draftCleared?: boolean;
}
const STORE = "forge-web.intents";
const REVS = "forge-web.draft-revisions";
const pending = (i: Intent) => !i.uncertain && (!i.receipt || ["queued", "running"].includes(i.receipt.state));
function savedIntents(): Record<string, Intent> {
  try { return JSON.parse(window.sessionStorage.getItem(STORE) || "{}"); } catch { return {}; }
}

export default function App() {
  // Nothing is selected until the first coherent pair has settled (plan §3.9); the stored
  // selection is an input to the default, read once.
  const stored = useRef(window.localStorage.getItem("forge-web.selection"));
  const [selected, setSelected] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>(() => {
    try { return JSON.parse(window.sessionStorage.getItem("forge-web.drafts") || "{}"); } catch { return {}; }
  });
  const [draftRevs, setDraftRevs] = useState<Record<string, number>>(() => {
    try { return JSON.parse(window.sessionStorage.getItem(REVS) || "{}"); } catch { return {}; }
  });
  // Draft key → the ask chosen explicitly for that draft (plan §3.5 rule 3).
  const [targets, setTargets] = useState<Record<string, string>>(loadTargets);
  const [intents, setIntents] = useState<Record<string, Intent>>(savedIntents);
  // "Send and next" (plan §3.6): in memory only.
  const [advance, setAdvance] = useState<{ from: string; requestId: string } | null>(null);
  const current = useRef(intents);
  const sending = useRef(new Set<string>());
  const [projectId, setProjectId] = useState("");
  const [name, setName] = useState("");
  const [spawnOpen, setSpawnOpen] = useState(false);
  const theme = useTheme();
  const fleet = useQuery({ queryKey: ["fleet"], queryFn: getFleet, refetchInterval: 1000 });
  // Test sessions are hidden here, once; everything below reads the visible fleet except the
  // lookups that must find any live session (recovery, receipts, a just-launched session).
  const [showTest, setShowTest] = useState(loadShowTest);
  useEffect(() => { saveShowTest(showTest); }, [showTest]);
  const allSessions = fleet.data;
  const snapshot = useMemo(() => visibleFleet(allSessions, showTest), [allSessions, showTest]);
  const tests = testCount(allSessions);
  const details = useSessionDetails(snapshot, selected);
  const settled = details.settled;
  const update = useCallback((owner: string, change: Partial<Intent>, requestId?: string) => {
    setIntents(old => {
      if (requestId && old[owner]?.body.request_id !== requestId) return old;
      const next = { ...old, [owner]: { ...old[owner]!, ...change } };
      current.current = next;
      return next;
    });
  }, []);
  useEffect(() => { current.current = intents; window.sessionStorage.setItem(STORE, JSON.stringify(intents)); }, [intents]);
  useEffect(() => { window.sessionStorage.setItem("forge-web.drafts", JSON.stringify(drafts)); }, [drafts]);
  useEffect(() => { window.sessionStorage.setItem(REVS, JSON.stringify(draftRevs)); }, [draftRevs]);
  useEffect(() => { saveTargets(targets); }, [targets]);
  // The reply box empties as soon as Send is pressed (see `act`). If that send then fails or its
  // outcome is uncertain, the text goes back into the box, unless the owner has typed since.
  useEffect(() => {
    for (const i of Object.values(intents)) {
      const r = i.receipt;
      if (!["message", "answer"].includes(i.action) || !i.draftKey || i.draftCleared) continue;
      const done = Boolean(r && r.state === "exited" && r.components.delivered === true
        && r.request_id === i.body.request_id && r.session_key === i.owner);
      const failed = Boolean(i.retry || i.uncertain || (r && r.state === "exited" && r.components.delivered === false));
      if (!done && !failed) continue;
      const key = i.draftKey;
      const text: string = typeof i.body.text === "string" ? i.body.text : "";
      if (failed && text && (draftRevs[key] ?? 0) === i.draftRevision) {
        setDrafts(old => (old[key] ? old : { ...old, [key]: text }));
        setDraftRevs(old => ({ ...old, [key]: (old[key] ?? 0) + 1 }));
      }
      if (done) setTargets(old => { if (!(key in old)) return old; const next = { ...old }; delete next[key]; return next; });
      update(i.owner, { draftCleared: true }, i.body.request_id);
    }
  }, [intents, draftRevs, update]);
  useEffect(() => { if (selected) window.localStorage.setItem("forge-web.selection", selected); }, [selected]);
  const rows = useMemo(() => settled ? buildInbox(settled.fleet, settled.details, intents) : null, [settled, intents]);
  // Default selection (plan §3.9): applied once from the first coherent pair, and again only
  // when the selection is empty or its session left the fleet with no recovery intent.
  const defaulted = useRef(false);
  const selectedNow = useRef(selected);
  selectedNow.current = selected;
  useEffect(() => {
    if (!settled || !rows || settled.fleet.tmux_state !== "ok") return;
    const chosen = selectedNow.current;
    const live = chosen !== null && settled.fleet.sessions.some(s => s.identity.key === chosen);
    if (chosen !== null && (live || intentOpen(current.current[chosen]))) { defaulted.current = true; return; }
    const next = defaultSelection(settled.fleet, rows, defaulted.current ? null : stored.current, current.current);
    defaulted.current = true;
    if (next !== chosen) setSelected(next);
  }, [settled, rows]);
  // The spawn form is forced open while no session is live, and stays open until closed.
  const noLive = Boolean(snapshot && snapshot.sessions.length === 0);
  useEffect(() => { if (noLive) setSpawnOpen(true); }, [noLive]);
  useEffect(() => {
    if (!snapshot) return;
    for (const i of Object.values(current.current)) {
      if (pending(i) && i.instance !== snapshot.server_instance) {
        update(i.owner, { uncertain: true, retry: false, error: "Server restarted: outcome uncertain. Refresh authoritative state before acting; this intent will not be replayed." });
      }
    }
  }, [snapshot, update]);
  useEffect(() => {
    const tick = async () => {
      for (const i of Object.values(current.current)) {
        if (!pending(i) || !i.receipt) continue;
        try {
          const receipt = await getOperation(i.receipt.operation_id);
          update(i.owner, { receipt, uncertain: receipt.state === "unknown", error: undefined }, i.body.request_id);
        } catch { update(i.owner, { error: "Operation status unavailable; still reconciling the same intent." }, i.body.request_id); }
      }
    };
    const timer = setInterval(() => { void tick(); }, 500);
    return () => clearInterval(timer);
  }, [update]);
  const submit = useCallback(async (i: Intent) => {
    if (sending.current.has(i.owner)) return;
    sending.current.add(i.owner);
    update(i.owner, { ...i, receipt: undefined, error: undefined, retry: false, uncertain: false });
    try {
      const receipt = i.action === "spawn" ? await postSpawn(i.body) : await postAction(i.owner, i.action, i.body);
      update(i.owner, { receipt, error: undefined, retry: false });
    } catch (e) {
      if (e instanceof ApiProblem) update(i.owner, { error: `${e.problem.code}: ${e.problem.detail}`, uncertain: true });
      else update(i.owner, { error: "Response lost; reconcile this exact request before another action.", retry: true });
    } finally { sending.current.delete(i.owner); }
  }, [update]);
  const act = useCallback((action: string, body: Omit<ActionBody, "request_id" | "revision">): string | null => {
    if (!selected || !snapshot || (current.current[selected] && pending(current.current[selected]!))) return null;
    const dk = `${selected}:composer`;
    const requestId = newRequestId();
    const reply = action === "message" || action === "answer";
    const sentRev = (draftRevs[dk] ?? 0) + 1;
    if (reply) {
      // Empty the reply box right away; the sent text is kept on the intent in case it fails.
      setDrafts(old => { if (!(dk in old)) return old; const next = { ...old }; delete next[dk]; return next; });
      setDraftRevs(old => ({ ...old, [dk]: sentRev }));
    }
    void submit({ owner: selected, ownerLabel: (allSessions ?? snapshot).sessions.find(s=>s.identity.key===selected)?.identity.name ?? selected, action, instance: snapshot.server_instance,
      ...(reply ? { draftKey: dk, draftRevision: sentRev } : {}),
      body: { ...body, request_id: requestId, revision: snapshot.revision, expected_server_instance: snapshot.server_instance } });
    return requestId;
  }, [selected, snapshot, allSessions, submit, draftRevs]);
  // A manual selection cancels a pending "Send and next".
  const select = useCallback((key: string) => { setAdvance(null); setSelected(key); }, []);
  // "Send and next" when at least one OTHER Needs-you row is not covered, whichever group the
  // selected session is in (plan §3.6).
  const sendLabel = rows && rows.some(r => r.key !== selected && r.group === "needs" && !r.covered) ? "Send and next" : "Send";
  const send = useCallback((action: string, body: Omit<ActionBody, "request_id" | "revision">) => {
    const requestId = act(action, body);
    if (requestId && selected && sendLabel === "Send and next") setAdvance({ from: selected, requestId });
  }, [act, selected, sendLabel]);
  // Advance on confirmed delivery of that exact request; cancel on refusal, failure, uncertainty
  // or delivered-false. A lost response keeps waiting ("Reconcile same request" completes it).
  useEffect(() => {
    if (!advance) return;
    const i = intents[advance.from];
    if (!i || i.body.request_id !== advance.requestId) { setAdvance(null); return; }
    const r = i.receipt;
    if (i.uncertain) { setAdvance(null); return; }
    if (!r || r.state === "queued" || r.state === "running") return;
    if (r.state === "exited" && r.request_id === advance.requestId && r.components.delivered === true) {
      setAdvance(null);
      if (selectedNow.current === advance.from && rows) {
        const next = nextNeedsYou(rows, advance.from);
        if (next) setSelected(next);
      }
      return;
    }
    setAdvance(null);
  }, [advance, intents, rows]);
  const draftKeyOf = selected ? `${selected}:composer` : "";
  const chooseAsk = useCallback((askKey: string | undefined) => {
    if (!draftKeyOf) return;
    setTargets(old => {
      if (askKey === undefined) { if (!(draftKeyOf in old)) return old; const next = { ...old }; delete next[draftKeyOf]; return next; }
      return { ...old, [draftKeyOf]: askKey };
    });
  }, [draftKeyOf]);
  const spawn = intents.spawn;
  // Select the session a launch named, by its exact name AND root: a session that started
  // (spawned), is alive but half-populated (partial), or was already running under the typed
  // name. "refused_reuse" names no session and selects nothing.
  useEffect(() => {
    const r = spawn?.receipt;
    if (!snapshot || !r || spawn.uncertain) return;
    const c = r.components;
    const named = (r.state === "exited" && (c.spawn_result === "spawned" || c.spawn_result === "partial"))
      || (r.state === "refused" && c.spawn_result === "already_running");
    if (!named || !c.launch_session || !c.launch_root) return;
    const found = (allSessions ?? snapshot).sessions.find(s => s.identity.name === c.launch_session && s.identity.root === c.launch_root);
    if (found) { setSelected(found.identity.key); update("spawn", { uncertain: true }); }
  }, [snapshot, allSessions, spawn, update]);
  const count = rows ? needCount(rows) : 0;
  const selectedDetail = details.selectedDetail;
  const boardOk = Boolean(snapshot && snapshot.board.collection_state === "ok" && !snapshot.board.stale
    && !snapshot.board.unavailable_reason && snapshot.board.last_success_age_s !== null);
  const projectItems = snapshot?.projects?.items ?? [];
  const chosenProject = projectItems.some(p => p.id === projectId) ? projectId
    : (projectItems.find(p => p.launchable) ?? projectItems[0])?.id ?? "";
  const selectedIntent = selected ? intents[selected] : undefined;
  const draftKey = selected ? `${selected}:composer` : "";
  const retry = (i: Intent | undefined) => i?.retry && !i.uncertain && (
    <button onClick={() => { void submit(i); }}>Reconcile same request</button>
  );
  const spawnForm = <SpawnForm snapshot={snapshot} projectId={chosenProject} onProject={setProjectId} name={name} onName={setName}
    busy={Boolean(spawn && pending(spawn))} open={spawnOpen} forced={noLive} onToggle={setSpawnOpen}
    onStart={() => { if (snapshot && chosenProject) void submit({ owner: "spawn", action: "spawn", instance: snapshot.server_instance,
      body: { request_id: newRequestId(), revision: snapshot.revision, expected_server_instance: snapshot.server_instance, project_id: chosenProject, ...(name ? { name } : {}) } }); }}
    receipt={spawn?.receipt} error={spawn?.error} recovery={retry(spawn)} />;
  return <div className="shell">
    <header className="product-head">
      <strong className="product-name">Forge Command Center</strong>
      <span className="head-actions">
        {count > 0 && <span className="need-count">{count} need you</span>}
        <button className="theme-toggle" onClick={theme.toggle}>{theme.label}</button>
      </span>
    </header>
    <div className="app">
    <aside className="fleet">
      {snapshot && !snapshot.mutations_enabled && <p role="status">Read-only: {snapshot.mutations_detail}</p>}
      {snapshot?.tmux_state === "unavailable" && <p role="status">tmux unavailable; retained fleet is stale. {snapshot.tmux_detail}</p>}
      {fleet.isError && <p role="status">Backend unreachable; cached data is stale.</p>}
      {snapshot && !boardOk && <p role="status">Board: {snapshot.board.collection_state} · last successful read {snapshot.board.last_success_age_s === null ? "never" : `${Math.floor(snapshot.board.last_success_age_s)}s ago`}. {snapshot.board.unavailable_reason} {snapshot.board.stale && "Source heartbeat stale."}</p>}
      {Object.values(intents).filter(i => i.owner !== "spawn" && i.owner !== selected
        && (pending(i) || i.uncertain) && !allSessions?.sessions.some(s => s.identity.key === i.owner))
        .map(i => <button key={i.owner} onClick={() => select(i.owner)}>Recover operation for {i.ownerLabel ?? i.owner}</button>)}
      <div className="fleet-list">
        {tests > 0 && <p className="test-toggle">
          <button type="button" className="link" aria-pressed={showTest} onClick={() => setShowTest(v => !v)}>
            {showTest ? "Hide test sessions" : `Show ${tests} test session${tests === 1 ? "" : "s"}`}
          </button>
        </p>}
        <Inbox fleet={snapshot ?? null} rows={rows} selected={selected} onSelect={select} projectNames={projectNames(snapshot)} />
        <ProjectsPanel fleet={snapshot ?? null} selected={selected} onSelect={select}
          onStartIn={id => { setProjectId(id); setSpawnOpen(true); }} onChanged={() => { void fleet.refetch(); }} />
        {boardOk && <p className="inbox-foot"><span className="live" title={`Session data last read ${Math.floor(snapshot!.board.last_success_age_s ?? 0)}s ago`}>Live</span></p>}
      </div>
      {!noLive && spawnForm}
    </aside>
    <main className="detail">
      {!selected && noLive && spawnForm}
      {!selected && !noLive && <p className="empty">{settled ? "Select a session in the inbox." : "Loading sessions…"}</p>}
      {selected && details.selectedIsError && <p role="alert">{details.selectedError instanceof ApiProblem && details.selectedError.status === 404
        ? "Session absent from the latest confirmed inventory. Select another."
        : "Session data unavailable; retained detail is stale."}</p>}
      {/* Outside-detail recovery ONLY when the detail is missing (departed/unavailable session);
          otherwise the outcome renders once, beside the control that produced it. */}
      {selected && !(selectedDetail && snapshot) && <>
        {retry(selectedIntent)}
        {selectedIntent?.receipt && <Receipt receipt={selectedIntent.receipt} />}
        {selectedIntent?.error && <p role="alert">{selectedIntent.error}</p>}
      </>}
      {selected && selectedDetail && snapshot && <>
        <SessionDetail key={selected} detail={selectedDetail}
          mutationsEnabled={snapshot.mutations_enabled && snapshot.tmux_state === "ok"}
          draft={drafts[draftKey] ?? ""}
          onDraftChange={v => { setDrafts(old => ({ ...old, [draftKey]: v }));
                                setDraftRevs(old => ({ ...old, [draftKey]: (old[draftKey] ?? 0) + 1 })); }}
          onAction={act} onSend={send} sendLabel={sendLabel}
          chosenAsk={targets[draftKey]} onChooseAsk={chooseAsk} onDetailsOpen={() => setAdvance(null)}
          busy={Boolean(selectedIntent && pending(selectedIntent))}
          receipt={null} problem={null} draftTick={0}
          outcome={selectedIntent && selectedIntent.owner === selected ? {
            action: selectedIntent.action, requestId: selectedIntent.body.request_id,
            receipt: selectedIntent.receipt, error: selectedIntent.error,
            recovery: retry(selectedIntent) || undefined,
          } : null} />
      </>}
    </main>
    </div>
  </div>;
}
