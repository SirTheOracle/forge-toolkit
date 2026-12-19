import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiProblem, getDormantSessions, getFleet, getOperation, newRequestId, postAction, postSpawn, postEndPreview, postFinishEnd } from "./api";
import EndSession from "./components/EndSession";
import EndNotices from "./components/EndNotices";
import type { ActionBody } from "./api";
import type { DormantSessions, EndNotice, EndPreview, OperationReceipt } from "./types";
import Inbox from "./components/Inbox";
import type { InboxFilter } from "./components/Inbox";
import SessionDetail from "./components/SessionDetail";
import SpawnForm from "./components/SpawnForm";
import ProjectPicker from "./components/ProjectPicker";
import ProjectRail from "./components/ProjectRail";
import ProjectManager from "./components/ProjectManager";
import type { ManagerOpen } from "./components/ProjectManager";
import Icon from "./components/Icon";
import { Receipt } from "./components/ActionCards";
import { useTheme } from "./hooks/useTheme";
import { useSessionDetails } from "./hooks/useSessionDetails";
import { loadTargets, saveTargets } from "./hooks/useReplyTarget";
import { buildInbox, defaultSelection, intentOpen, needCount, nextNeedsYou } from "./inbox";
import {
  NO_PROJECT, UNASSIGNED_TESTS, inScope, loadPanels, loadScope, loadTests, memberships, normalizeScope,
  reconcileScope, reconcileTests, savePanels, saveScope, saveTests, withDisclosedTests,
} from "./scope";
import type { Panels, Scope } from "./scope";

interface Intent {
  owner: string; ownerLabel?: string; action: string; body: ActionBody; instance: string;
  finishKey?: string;
  receipt?: OperationReceipt; error?: string; retry?: boolean; uncertain?: boolean;
  /** cc-start-name-error: the server refused this request outright (a 4xx other than
   * request_id_conflict). Nothing ran, so it is not pending and the form is usable again. */
  refused?: boolean;
  /** Composer sends only: which draft, at which edit revision, and whether it was cleared. */
  draftKey?: string; draftRevision?: number; draftCleared?: boolean;
  /** Spawns only (cc-start-session-picker): blank name, typed name, or a listed row's Resume. */
  kind?: "new" | "typed" | "resume";
}
const STORE = "forge-web.intents";
const REVS = "forge-web.draft-revisions";
const pending = (i: Intent) => !i.uncertain && !i.refused && (!i.receipt || ["queued", "running"].includes(i.receipt.state));
function savedIntents(): Record<string, Intent> {
  try { return JSON.parse(window.sessionStorage.getItem(STORE) || "{}"); } catch { return {}; }
}

export default function App() {
  // Nothing is selected until the first coherent pair has settled (plan §3.9); the stored
  // selection is an input to the default, read once.
  const stored = useRef(window.localStorage.getItem("forge-web.selection"));
  const [selected, setSelected] = useState<string | null>(null);
  // An explicit reconciliation can settle after its session has already departed. Keep that
  // request's receipt reachable until the owner chooses another session.
  const reviewedRecovery = useRef<{ owner: string; requestId: string } | null>(null);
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
  // cc-start-session-picker: a Resume the refreshed list no longer offered (nothing was sent).
  const [resumeNotice, setResumeNotice] = useState("");
  const spawnButton = useRef<HTMLButtonElement>(null);
  const theme = useTheme();
  const fleet = useQuery({ queryKey: ["fleet"], queryFn: getFleet, refetchInterval: 1000 });
  // Project scope, per-project test disclosure and the two panel toggles (D10: saved by project
  // id; the inbox filter and the selection are not). Undisclosed test sessions are removed here,
  // once (`snapshot`); the project scope filters only the inbox rows (`scoped`). The lookups that
  // must find any live session (recovery, receipts, a just-launched session) read `allSessions`.
  const [scope, setScope] = useState<Scope>(loadScope);
  const [shownTests, setShownTests] = useState<string[]>(loadTests);
  const [savedPanels, setSavedPanels] = useState<Panels>(loadPanels);
  const [threadFocused, setThreadFocused] = useState(false);
  const panels = threadFocused ? { projects: true, sessions: true } : savedPanels;
  const [filter, setFilter] = useState<InboxFilter>("all");
  // The session pane's "Context used" disclosure (command-center-activity-banner, C7): held here,
  // above the keyed SessionDetail, so a session switch, polling and rail toggles keep the choice.
  // In memory only: a full reload opens collapsed again, as in the approved preview.
  const [contextOpen, setContextOpen] = useState(false);
  const [announce, setAnnounce] = useState("");
  const [manager, setManager] = useState<ManagerOpen | null>(null);
  const [endOpen, setEndOpen] = useState(false);
  const [endPreview, setEndPreview] = useState<EndPreview | null>(null);
  const [endMessage, setEndMessage] = useState("");
  const managerEntry = useRef<HTMLElement | null>(null);
  const projectsToggle = useRef<HTMLButtonElement>(null);
  useEffect(() => { saveScope(scope); }, [scope]);
  useEffect(() => { saveTests(shownTests); }, [shownTests]);
  useEffect(() => { savePanels(savedPanels); }, [savedPanels]);
  const allSessions = fleet.data;
  // Deleted projects leave the saved scope and disclosures (only an OK store reconciles).
  useEffect(() => {
    setScope((old) => reconcileScope(old, allSessions));
    setShownTests((old) => reconcileTests(old, allSessions));
  }, [allSessions]);
  const members = useMemo(() => memberships(allSessions), [allSessions]);
  const projectItems = useMemo(() => allSessions?.projects?.items ?? [], [allSessions]);
  const testSet = useMemo(() => new Set(shownTests), [shownTests]);
  const snapshot = useMemo(() => withDisclosedTests(allSessions, members, testSet), [allSessions, members, testSet]);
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
      const failed = Boolean(i.retry || i.uncertain || i.refused || (r && r.state === "exited" && r.components.delivered === false));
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
  // A refused reply covers nothing: it is left out, so its item stays in the inbox.
  const rows = useMemo(() => settled ? buildInbox(settled.fleet, settled.details,
    Object.fromEntries(Object.entries(intents).filter(([, i]) => !i.refused))) : null, [settled, intents]);
  // The inbox, its Needs-you count, "Send and next" and the default selection read these.
  const scoped = useMemo(() => rows && rows.filter((row) => inScope(row.card, members.get(row.key), scope, testSet)),
    [rows, members, scope, testSet]);
  // Default selection (plan §3.9): applied once from the first coherent pair, and again only
  // when the selection is empty or its session left the fleet with no recovery intent.
  const defaulted = useRef(false);
  const selectedNow = useRef(selected);
  selectedNow.current = selected;
  useEffect(() => {
    if (!settled || !scoped || settled.fleet.tmux_state !== "ok") return;
    const chosen = selectedNow.current;
    const live = chosen !== null && settled.fleet.sessions.some(s => s.identity.key === chosen);
    const intent=current.current[chosen ?? ""];
    const ended=Boolean(intent?.action==="end" && intent.receipt?.components.end_components
      ?.some(row=>row.name==="tmux" && row.state==="done"));
    const recovered = reviewedRecovery.current;
    const reviewing = recovered?.owner === chosen && recovered.requestId === intent?.body.request_id;
    if (chosen !== null && (live || (!ended && (intentOpen(intent) || reviewing)))) {
      defaulted.current = true;
      return;
    }
    const visible = { ...settled.fleet, sessions: scoped.map((row) => row.card) };
    const next = defaultSelection(visible, scoped, defaulted.current ? null : stored.current, current.current);
    defaulted.current = true;
    if (next !== chosen) setSelected(next);
  }, [settled, scoped]);
  // D9: a live selection that leaves the scope moves to the first visible row (its draft is kept).
  // A departed session keeps the recovery rules above.
  useEffect(() => {
    if (!settled || !scoped || settled.fleet.tmux_state !== "ok") return;
    const chosen = selectedNow.current;
    if (chosen === null || !settled.fleet.sessions.some(s => s.identity.key === chosen)) return;
    if (scoped.some((row) => row.key === chosen)) return;
    setAdvance(null);
    setSelected(scoped[0]?.key ?? null);
  }, [settled, scoped]);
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
          if (i.action === "end" && receipt.state === "refused"
              && ["preview_stale", "preview_expired"].includes(receipt.components.refusal_code ?? "")) {
            setEndPreview(receipt.components.end_preview ?? null);
            setEndMessage(receipt.components.refusal_code === "preview_expired"
              ? "The confirmation expired. Check the refreshed facts again."
              : "These facts changed since you opened this. Check them again.");
            setEndOpen(true);
          }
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
    update(i.owner, { ...i, receipt: undefined, error: undefined, retry: false, uncertain: false, refused: false });
    try {
      const receipt = i.action === "spawn" ? await postSpawn(i.body)
        : i.action === "finish" && i.finishKey ? await postFinishEnd(i.finishKey, i.body)
        : await postAction(i.owner, i.action, i.body);
      update(i.owner, { receipt, error: undefined, retry: false });
    } catch (e) {
      if (i.action === "end" && e instanceof ApiProblem && e.problem.code === "preview_stale" && e.problem.end_preview) {
        setEndPreview(e.problem.end_preview); setEndMessage(e.problem.detail); setEndOpen(true);
        update(i.owner,{error:undefined,uncertain:false,retry:false});
      } else if (i.action === "end" && e instanceof ApiProblem && e.problem.code === "preview_expired") {
        setEndPreview(null); setEndMessage("The confirmation expired. Check the refreshed facts again."); setEndOpen(true);
        update(i.owner,{error:undefined,uncertain:false,retry:false});
      } else if (e instanceof ApiProblem) {
        // A 4xx other than request_id_conflict is a definite refusal: nothing ran. Anything else
        // (a 5xx, a conflicting request id) leaves the outcome unknown.
        const definite = e.status >= 400 && e.status < 500 && e.problem.code !== "request_id_conflict";
        update(i.owner, { error: e.problem.detail, uncertain: !definite, refused: definite });
      }
      else update(i.owner, { error: "Response lost; reconcile this exact request before another action.", retry: true });
    } finally { sending.current.delete(i.owner); }
  }, [update]);
  // An action for an EXPLICIT session (the row's Stop names its own key); `act` is the selected one.
  const actOn = useCallback((owner: string, action: string, body: Omit<ActionBody, "request_id" | "revision">): string | null => {
    if (!snapshot || (action !== "end" && current.current[owner] && pending(current.current[owner]!))) return null;
    const dk = `${owner}:composer`;
    const requestId = newRequestId();
    const reply = action === "message" || action === "answer";
    const sentRev = (draftRevs[dk] ?? 0) + 1;
    if (reply) {
      // Empty the reply box right away; the sent text is kept on the intent in case it fails.
      setDrafts(old => { if (!(dk in old)) return old; const next = { ...old }; delete next[dk]; return next; });
      setDraftRevs(old => ({ ...old, [dk]: sentRev }));
    }
    void submit({ owner, ownerLabel: (allSessions ?? snapshot).sessions.find(s=>s.identity.key===owner)?.identity.name ?? owner, action, instance: snapshot.server_instance,
      ...(reply ? { draftKey: dk, draftRevision: sentRev } : {}),
      body: { ...body, request_id: requestId, revision: snapshot.revision, expected_server_instance: snapshot.server_instance } });
    return requestId;
  }, [snapshot, allSessions, submit, draftRevs]);
  const act = useCallback((action: string, body: Omit<ActionBody, "request_id" | "revision">): string | null =>
    selected ? actOn(selected, action, body) : null, [selected, actOn]);
  const openEnd = useCallback(async () => {
    if (!selected) return;
    setEndOpen(true); setEndPreview(null); setEndMessage("Checking what is in flight…");
    try { setEndPreview(await postEndPreview(selected)); setEndMessage(""); }
    catch { setEndMessage("Could not check some facts. Unknown facts are shown below."); }
  }, [selected]);
  const confirmEnd = useCallback((token: string) => {
    if (act("end", { preview_token: token }) !== null) { setEndOpen(false); setEndPreview(null); }
  }, [act]);
  const finishEnd = useCallback((notice: EndNotice) => {
    const existing=current.current[`end:${notice.end_id}`];
    if (!snapshot || (existing && pending(existing))) return;
    void submit({owner:`end:${notice.end_id}`, ownerLabel:notice.name, action:"finish",
      finishKey:notice.end_key, instance:snapshot.server_instance,
      body:{request_id:newRequestId(),revision:snapshot.revision,
        expected_server_instance:snapshot.server_instance}});
  }, [snapshot, submit]);

  const stopRow = useCallback((key: string) => {
    if (actOn(key, "stop", { control: "stop" }) === null) return;
    const name = (allSessions ?? snapshot)?.sessions.find(s => s.identity.key === key)?.identity.name ?? key;
    setAnnounce(`Stop requested for ${name}.`);
  }, [actOn, allSessions, snapshot]);
  // A manual selection cancels a pending "Send and next".
  const select = useCallback((key: string) => {
    reviewedRecovery.current = null;
    setAdvance(null);
    setSelected(key);
  }, []);
  // "Send and next" when at least one OTHER Needs-you row is not covered, whichever group the
  // selected session is in (plan §3.6).
  const sendLabel = scoped && scoped.some(r => r.key !== selected && r.group === "needs" && !r.covered) ? "Send and next" : "Send";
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
    if (i.uncertain || i.refused) { setAdvance(null); return; }
    if (!r || r.state === "queued" || r.state === "running") return;
    if (r.state === "exited" && r.request_id === advance.requestId && r.components.delivered === true) {
      setAdvance(null);
      if (selectedNow.current === advance.from && scoped) {
        const next = nextNeedsYou(scoped, advance.from);
        if (next) setSelected(next);
      }
      return;
    }
    setAdvance(null);
  }, [advance, intents, scoped]);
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
    if (found) {
      setSelected(found.identity.key);
      update("spawn", { uncertain: true });
      // A launch selected by its receipt is visible, even in a project outside the current subset.
      const owner = members.get(found.identity.key)?.project.id ?? NO_PROJECT;
      setScope((old) => (old === null || old.includes(owner) ? old : normalizeScope([...old, owner], projectItems)));
    }
  }, [snapshot, allSessions, spawn, update, members, projectItems]);
  const count = (scoped ? needCount(scoped) : 0) + (snapshot?.unattributed_prompt_rows?.length ?? 0);
  const selectedDetail = details.selectedDetail;
  const boardOk = Boolean(snapshot && snapshot.board.collection_state === "ok" && !snapshot.board.stale
    && !snapshot.board.unavailable_reason && snapshot.board.last_success_age_s !== null);
  const chosenProject = projectItems.some(p => p.id === projectId) ? projectId
    : (projectItems.find(p => p.launchable) ?? projectItems[0])?.id ?? "";
  // cc-start-session-picker: the chosen project's not-running sessions. Fetched only while the
  // New session popover is open, for a launchable project; keyed by project AND directory, so a
  // repoint under the same id refetches and an answer for another project is never rendered.
  const queryClient = useQueryClient();
  const chosen = projectItems.find(p => p.id === chosenProject);
  const chosenDirectory = chosen?.directory ?? "";
  const dormant = useQuery({
    queryKey: ["dormant", chosenProject, chosenDirectory],
    queryFn: () => getDormantSessions(chosenProject),
    enabled: spawnOpen && !panels.sessions && Boolean(chosen?.launchable),
    refetchInterval: 5000, retry: false,
  });
  // Self-correction against the 1 s fleet: a "dormant" row whose name has gone live is hidden.
  // "not_resumable" rows are never hidden (they are promised visible).
  const liveNames = useMemo(() => new Set((allSessions ?? snapshot)?.sessions.map(s => s.identity.name) ?? []),
    [allSessions, snapshot]);
  const dormantView = useMemo(() => dormant.data && {
    ...dormant.data, items: dormant.data.items.filter(i => !(i.status === "dormant" && liveNames.has(i.name))),
  }, [dormant.data, liveNames]);
  // The fleet's tmux state changing (either way) refetches the list, so a recovered tmux
  // re-enables Resume within one poll and a regression never leaves a 5 s-old "ok" list offered.
  const fleetTmux = allSessions?.tmux_state;
  const lastTmux = useRef(fleetTmux);
  useEffect(() => {
    if (lastTmux.current !== undefined && lastTmux.current !== fleetTmux) void queryClient.invalidateQueries({ queryKey: ["dormant"] });
    lastTmux.current = fleetTmux;
  }, [fleetTmux, queryClient]);
  // A launch outcome (including the recovery of an original Resume body) refetches the list.
  const spawnSettled = spawn?.receipt && !pending(spawn) ? `${spawn.receipt.operation_id}:${spawn.receipt.state}` : "";
  useEffect(() => { if (spawnSettled) void queryClient.invalidateQueries({ queryKey: ["dormant"] }); }, [spawnSettled, queryClient]);
  useEffect(() => { setResumeNotice(""); }, [chosenProject]);
  // One body builder for every start: the same "spawn" intent, submit, pending and retry contracts.
  const startSpawn = (nameArg: string | undefined, kind: NonNullable<Intent["kind"]>): boolean => {
    if (!snapshot || !chosenProject) return false;
    void submit({ owner: "spawn", action: "spawn", kind, instance: snapshot.server_instance,
      body: { request_id: newRequestId(), revision: snapshot.revision, expected_server_instance: snapshot.server_instance, project_id: chosenProject, ...(nameArg ? { name: nameArg } : {}) } });
    return true;
  };
  // Read after the pre-send await: the CURRENT project, directory, live names and body builder
  // (so the Resume body carries the fleet revision of the moment it is sent).
  const latest = useRef({ project: chosenProject, directory: chosenDirectory, liveNames, startSpawn });
  latest.current = { project: chosenProject, directory: chosenDirectory, liveNames, startSpawn };
  // Resume (orchestrator default 1): refresh the list first; send only if it still offers that row
  // for the same project and directory. Resolves true when the start was sent.
  const resumeRow = async (row: string): Promise<boolean> => {
    if (!chosen || (spawn && pending(spawn))) return false;
    const project = chosenProject, directory = chosenDirectory;
    setResumeNotice("");
    let fresh: DormantSessions;
    try {
      fresh = await queryClient.fetchQuery({ queryKey: ["dormant", project, directory],
        queryFn: () => getDormantSessions(project), staleTime: 0 });
    } catch { return false; }                          // the list shows its error state
    if (latest.current.project !== project || latest.current.directory !== directory) return false;
    const offered = fresh.state === "ok" && fresh.project_id === project && !latest.current.liveNames.has(row)
      && fresh.items.some(i => i.name === row && i.status === "dormant");
    if (!offered) { setResumeNotice(`${row} can no longer be resumed. The list has been refreshed.`); return false; }
    return latest.current.startSpawn(row, "resume");
  };
  const spawnComps = spawn?.receipt?.components;
  const receiptNotice = spawn?.kind === "resume" && spawn.receipt?.state === "exited" && spawnComps?.worktree_resumed === false
    && (spawnComps.spawn_result === "spawned" || spawnComps.spawn_result === "partial")
    ? `${String(spawn.body.name ?? "")} could not be resumed, so a new session was started under that name.` : "";
  const selectedIntent = selected ? intents[selected] : undefined;
  const draftKey = selected ? `${selected}:composer` : "";
  const retry = (i: Intent | undefined) => i?.retry && !i.uncertain && (
    <button onClick={() => {
      if (i.owner !== "spawn") {
        reviewedRecovery.current = { owner: i.owner, requestId: i.body.request_id };
        if (allSessions && !allSessions.sessions.some((row) => row.identity.key === i.owner)) setAdvance(null);
      }
      void submit(i);
    }}>Reconcile same request</button>
  );
  const spawnForm = <SpawnForm snapshot={snapshot} projectId={chosenProject} onProject={setProjectId} name={name} onName={setName}
    busy={Boolean(spawn && pending(spawn))}
    onStart={() => { setResumeNotice(""); startSpawn(name || undefined, name ? "typed" : "new"); }}
    dormant={{ status: dormant.status, data: dormantView, error: dormant.error, refetch: () => { void dormant.refetch(); } }}
    onResume={resumeRow} now={snapshot?.generated_at} resumeNotice={resumeNotice} receiptNotice={receiptNotice}
    receipt={spawn?.receipt} error={spawn?.error} recovery={retry(spawn)} />;
  // Scope changes reset the inbox filter (D9) and are announced, as in the approved mock.
  const changeScope = (next: Scope) => {
    setScope(next);
    setFilter("all");
    setAnnounce(next === null ? "Showing all projects."
      : next.length === 1 && next[0] === NO_PROJECT ? "Showing sessions with no project."
      : `Showing ${next.length} project${next.length === 1 ? "" : "s"}.`);
  };
  const toggleProject = (id: string, checked: boolean) => {
    const current = (scope ?? projectItems.map((p) => p.id)).filter((x) => x !== NO_PROJECT);
    const next = checked ? [...current, id] : current.filter((x) => x !== id);
    if (next.length > 0) changeScope(normalizeScope(next, projectItems));
  };
  // "Show only X" is an explicit single-project scope, never the "every box checked" fold
  // (normalizeScope) the multi-select picker uses — with exactly one saved project the two
  // would otherwise collapse to the same thing and the scope chip would never appear.
  const onlyProject = (id: string | null) => changeScope(id === null ? null : [id]);
  // Disclosing a parent's tests reveals only those, and brings the parent into scope.
  const toggleTests = (id: string) => {
    const opening = !shownTests.includes(id);
    setShownTests((old) => (opening ? [...old, id] : old.filter((x) => x !== id)));
    if (opening && id !== UNASSIGNED_TESTS && scope !== null && !scope.includes(id)) {
      setScope(normalizeScope([...scope, id], projectItems));
    }
    setFilter("all");
  };
  const changePanels = (next: Panels) => {
    setThreadFocused(false);
    setSavedPanels(next);
  };
  const togglePanel = (panel: keyof Panels) => changePanels({ ...panels, [panel]: !panels[panel] });
  const showNeedsYou = () => {
    changePanels({ ...panels, sessions: false });
    setFilter("needs");
  };
  const scopedProject = scope && scope.length === 1 ? projectItems.find((p) => p.id === scope[0]) : undefined;
  const toggleSpawn = () => {
    if (!spawnOpen && scopedProject?.launchable) setProjectId(scopedProject.id);
    setSpawnOpen((open) => !open);
  };
  const openManager = (entry: HTMLElement | null, open: ManagerOpen) => { managerEntry.current = entry; setManager(open); };
  const closeManager = () => {
    setManager(null);
    const entry = managerEntry.current;
    if (entry?.isConnected && !entry.closest("[hidden]") && window.getComputedStyle(entry).display !== "none") entry.focus();
    else projectsToggle.current?.focus();
  };
  const controlsEnabled = Boolean(snapshot && snapshot.mutations_enabled && snapshot.tmux_state === "ok");
  const projectsWritable = Boolean(snapshot && snapshot.mutations_enabled && snapshot.projects.state !== "unavailable");
  const saveable = selected ? allSessions?.projects?.unassigned.find((u) => u.session_key === selected && u.in_git) : undefined;
  const boardAge = snapshot?.board.last_success_age_s ?? null;
  const boardState = snapshot?.board.collection_state;
  const boardStatus = boardOk ? "Live" : `Board ${boardState === "ok" && snapshot?.board.stale ? "stale" : boardState}`;
  const boardTitle = !snapshot ? "" : boardOk ? `Session data last read ${Math.floor(boardAge ?? 0)}s ago`
    : [`Last successful read ${boardAge === null ? "never" : `${Math.floor(boardAge)}s ago`}`,
       snapshot.board.unavailable_reason, snapshot.board.stale ? "Source heartbeat stale." : null].filter(Boolean).join(" · ");
  const recover = Object.values(intents).filter(i => i.owner !== "spawn" && i.owner !== selected
    && (pending(i) || i.uncertain || i.refused) && !allSessions?.sessions.some(s => s.identity.key === i.owner));
  const banner = snapshot && (!snapshot.mutations_enabled || snapshot.tmux_state === "unavailable");
  const fold = (panel: keyof Panels, label: string) => (
    <button ref={panel === "projects" ? projectsToggle : undefined} type="button" className="fi-btn fi-fold"
      aria-controls={panel === "projects" ? "forge-project-panel" : "forge-inbox-panel"} aria-expanded={!panels[panel]}
      aria-label={`${panels[panel] ? "Expand" : "Collapse"} ${label} panel`} title={`${panels[panel] ? "Expand" : "Collapse"} ${label} panel`}
      onClick={() => togglePanel(panel)}>
      <Icon name={panels[panel] ? "panel-left-open" : "panel-left-close"} />
    </button>
  );
  return <div className="shell">
    <header className="fi-top product-head">
      <span className="fi-brand product-name"><span className="fi-mark" aria-hidden="true" />Forge<span className="brand-extra"> Command Center</span></span>
      <ProjectPicker projects={projectItems} scope={scope} onToggle={toggleProject} onAll={() => onlyProject(null)} />
      <div className="head-actions">
        {snapshot && <details className="fi-board-status" onKeyDown={(event) => {
          if (event.key === "Escape" && event.currentTarget.open) {
            event.currentTarget.open = false;
            event.currentTarget.querySelector("summary")?.focus();
          }
        }}>
          <summary className={boardOk ? "fi-board fi-board-ok" : "fi-board"} title={boardTitle}>{boardStatus}</summary>
          <p className="fi-pop">{boardTitle}</p>
        </details>}
        {snapshot && !snapshot.mutations_enabled && <span className="fi-board" title={snapshot.mutations_detail}>Read-only</span>}
        {count > 0 && <button type="button" className="fi-btn need-count" aria-controls="forge-inbox-panel" onClick={showNeedsYou}>
          {count} {count === 1 ? "needs" : "need"} you
        </button>}
        <button type="button" className="fi-btn fi-top-icon" aria-controls="forge-project-panel forge-inbox-panel"
          aria-label={threadFocused ? "Restore panels" : "Focus on thread"} title={threadFocused ? "Restore panels" : "Focus on thread"}
          onClick={() => setThreadFocused((focused) => !focused)}>
          <Icon name={threadFocused ? "minimize" : "maximize"} />
        </button>
        <button type="button" className="fi-btn fi-top-icon theme-toggle" aria-label={theme.label} title={theme.label} onClick={theme.toggle}>
          <Icon name={theme.shown === "dark" ? "sun" : "moon"} />
        </button>
      </div>
    </header>
    <div className="fi-columns" data-projects-collapsed={panels.projects || undefined} data-sessions-collapsed={panels.sessions || undefined}>
    <nav className="fi-rail" aria-label="Projects" data-panel="projects" data-collapsed={panels.projects || undefined}>
      <div className="fi-column-title"><h2>Projects</h2>{fold("projects", "Projects")}</div>
      <div id="forge-project-panel" hidden={panels.projects}>
        <ProjectRail fleet={allSessions ?? null} scope={scope} tests={testSet} onOnly={onlyProject} onTests={toggleTests}
          onManage={(entry) => openManager(entry, { projectId: (selected && members.get(selected)?.project.id) || projectItems[0]?.id || null })}
          onAdd={(entry) => openManager(entry, { projectId: null })} />
      </div>
    </nav>
    <section className="fi-inbox" aria-label="Sessions" data-panel="sessions" data-collapsed={panels.sessions || undefined}
      onKeyDown={(event) => { if (event.key === "Escape" && spawnOpen) { setSpawnOpen(false); spawnButton.current?.focus(); } }}>
      <div className="fi-column-title">
        <h2>Sessions</h2>
        <div className="fi-column-actions">
          {!panels.sessions && (
            <button ref={spawnButton} type="button" className="fi-btn" aria-expanded={spawnOpen} aria-controls="forge-spawn"
              onClick={toggleSpawn}><Icon name="plus" /> New session</button>
          )}
          {fold("sessions", "Sessions")}
        </div>
      </div>
      {/* In flow, not a floating overlay (unlike .fi-pop-end): forced open on an empty fleet and
          kept open once a session goes live (until closed), it must push the list down rather
          than cover the very row it is being kept open over. */}
      {!panels.sessions && spawnOpen && (
        <div className="fi-pop fi-pop-inline" id="forge-spawn" role="dialog" aria-label="Start a new session">{spawnForm}</div>
      )}
      <div id="forge-inbox-panel" hidden={panels.sessions}>
        <Inbox fleet={snapshot ?? null} rows={scoped} selected={selected} onSelect={select} filter={filter} onFilter={setFilter}
          members={members} projects={projectItems} onStop={stopRow}
          stopDisabled={(key) => !controlsEnabled || Boolean(intents[key] && pending(intents[key]!))} />
      </div>
    </section>
    <main className="fi-detail detail">
      {snapshot && <EndNotices notices={snapshot.ended ?? []} truncated={snapshot.ended_truncated ?? 0}
        incomplete={snapshot.ended_listing_incomplete ?? false} onFinish={finishEnd} />}
      {(banner || fleet.isError) && <div className="fi-banner">
        {snapshot && !snapshot.mutations_enabled && <p role="status">Read-only: {snapshot.mutations_detail}</p>}
        {snapshot?.tmux_state === "unavailable" && <p role="status">tmux unavailable; retained fleet is stale. {snapshot.tmux_detail}</p>}
        {fleet.isError && <p role="status">Backend unreachable; cached data is stale.</p>}
      </div>}
      {recover.length > 0 && <div className="fi-recover">
        {recover.map(i => <button key={i.owner} type="button" className="fi-btn" onClick={() => select(i.owner)}>Recover operation for {i.ownerLabel ?? i.owner}</button>)}
      </div>}
      {!selected && <p className="empty">{noLive ? "No live sessions. Start one with New session." : settled ? "Select a session in the inbox." : "Loading sessions…"}</p>}
      {/* New session is hidden while Sessions is collapsed (mock :525) and that state persists (D10):
          with no live session, the launch form must stay one control away. */}
      {!selected && noLive && panels.sessions && (
        <p className="empty"><button type="button" className="fi-btn" onClick={() => togglePanel("sessions")}>Expand Sessions to start a session</button></p>
      )}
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
          projectName={members.get(selected)?.project.name ?? null}
          onSaveAsProject={saveable ? (trigger) => openManager(trigger, { projectId: null,
            prefill: { name: saveable.suggested_name ?? "", directory: saveable.suggested_directory } }) : undefined}
          saveAsProjectDisabled={!projectsWritable}
          endOpen={endOpen} onEndOpen={() => { void openEnd(); }}
          endPanel={endOpen ? <EndSession name={selectedDetail.identity.name}
            root={selectedDetail.identity.root} preview={endPreview} loading={!endPreview}
            message={endMessage} disabled={!controlsEnabled}
            onConfirm={confirmEnd} onCancel={() => { setEndOpen(false); setEndPreview(null); }} /> : null}
          draft={drafts[draftKey] ?? ""}
          onDraftChange={v => { setDrafts(old => ({ ...old, [draftKey]: v }));
                                setDraftRevs(old => ({ ...old, [draftKey]: (old[draftKey] ?? 0) + 1 })); }}
          onAction={act} onSend={send} sendLabel={sendLabel}
          chosenAsk={targets[draftKey]} onChooseAsk={chooseAsk} onDetailsOpen={() => setAdvance(null)}
          contextOpen={contextOpen} onContextOpenChange={setContextOpen} now={snapshot.generated_at}
          workers={snapshot.sessions.find((s) => s.identity.key === selected)?.workers ?? null}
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
    <p className="fi-sr-only" role="status" aria-atomic="true">{announce}</p>
    {manager && allSessions && <ProjectManager fleet={allSessions} open={manager} onClose={closeManager}
      onChanged={() => { void fleet.refetch(); }} />}
  </div>;
}
