import { useEffect, useRef, useState } from "react";
import { ApiProblem, assignSession, clearAssignment, createProject, deleteProject, updateProject } from "../api";
import type { FleetSnapshot } from "../types";
import { memberships, projectCounts } from "../scope";
import { accentAt } from "../projects";
import DirectoryPicker from "./DirectoryPicker";
import Icon from "./Icon";

/** What the manager opens on. */
export interface ManagerOpen {
  /** The saved project to load; null opens the create editor. */
  projectId: string | null;
  /** Create-mode prefill from the backend suggestion (Save as project, D6). */
  prefill?: { name: string; directory: string | null };
}

interface Props {
  /** The UNFILTERED fleet: every live session can be assigned, tests included (D3). */
  fleet: FleetSnapshot;
  open: ManagerOpen;
  onClose: () => void;
  /** Re-read the fleet after any successful write. */
  onChanged: () => void;
}

const problemText = (e: unknown, fallback: string) =>
  e instanceof ApiProblem ? `${e.problem.code}: ${e.problem.detail}` : fallback;

/** Manage projects (approved mock): saved projects with regular live-session counts, one shared
 * editor for create and edit (name + Git repository folder through the server folder browser,
 * D2), session assignments, and a separately confirmed Remove project. */
export default function ProjectManager({ fleet, open, onClose, onChanged }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const nameInput = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const items = fleet.projects.items;
  const first = items.find((p) => p.id === open.projectId);
  const [editing, setEditing] = useState<string | null>(first?.id ?? null);
  const [name, setName] = useState(first?.name ?? open.prefill?.name ?? "");
  const [autoName, setAutoName] = useState(first ? "" : open.prefill?.name ?? "");
  const [directory, setDirectory] = useState<string | null>(first?.directory ?? open.prefill?.directory ?? null);
  const [pickerStart, setPickerStart] = useState<string | null>(first?.directory ?? open.prefill?.directory ?? null);
  const [browsing, setBrowsing] = useState(!first);
  const [problem, setProblem] = useState<string | null>(null);
  const [feedback, setFeedback] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [choice, setChoice] = useState("");
  const [focusProject, setFocusProject] = useState<string | null>(first?.id ?? null);

  // A modal dialog over the workspace; jsdom has no showModal, so fall back to `open`.
  useEffect(() => {
    const node = dialog.current;
    if (!node) return;
    try { if (!node.open) node.showModal(); } catch { node.setAttribute("open", ""); }
    if (!first) nameInput.current?.focus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  // Focus a project's list entry once it is rendered (after open, save or remove).
  useEffect(() => {
    if (!focusProject) return;
    const target = list.current?.querySelector<HTMLElement>(`[data-project="${focusProject}"]`);
    if (target) { target.focus(); setFocusProject(null); }
  }, [focusProject, items]);

  const close = () => {
    try { dialog.current?.close(); } catch { /* no dialog support */ }
    onClose();
  };
  const load = (id: string | null) => {
    const project = items.find((p) => p.id === id);
    setEditing(project?.id ?? null);
    setName(project?.name ?? "");
    setAutoName("");
    setDirectory(project?.directory ?? null);
    setPickerStart(project?.directory ?? null);
    setBrowsing(!project);
    setProblem(null);
    setFeedback("");
    setConfirming(false);
    setChoice("");
  };

  const writable = fleet.mutations_enabled && fleet.projects.state !== "unavailable";
  const blocked = !fleet.mutations_enabled ? `Read-only: ${fleet.mutations_detail}`
    : fleet.projects.state === "unavailable" ? `Projects are unavailable: ${fleet.projects.detail}` : "";
  const canSave = writable && !busy && Boolean(directory) && name.trim().length > 0;
  const project = items.find((p) => p.id === editing);
  const counts = projectCounts(fleet);
  const members = memberships(fleet);
  const assigned = project ? fleet.sessions.filter((c) => members.get(c.identity.key)?.project.id === project.id) : [];
  const available = project ? fleet.sessions.filter((c) => members.get(c.identity.key)?.project.id !== project.id) : [];

  const run = async (work: () => Promise<void>, failure: string) => {
    setBusy(true);
    setProblem(null);
    try { await work(); onChanged(); } catch (e) { setProblem(problemText(e, failure)); setFeedback(""); } finally { setBusy(false); }
  };
  const save = () => {
    if (!canSave || !directory) return;
    const was = editing;
    setFeedback("Saving…");
    void run(async () => {
      const saved = was ? await updateProject(was, { name: name.trim(), directory }) : await createProject({ name: name.trim(), directory });
      setEditing(saved.id);
      setName(saved.name);
      setDirectory(saved.directory);
      setPickerStart(saved.directory);
      setBrowsing(false);
      setAutoName("");
      setFeedback(was ? "Project changes saved." : "Project created.");
      setFocusProject(saved.id);
    }, "Saving the project failed.");
  };
  const assign = () => {
    const card = fleet.sessions.find((c) => c.identity.key === choice);
    if (!project || !card) return;
    void run(async () => {
      await assignSession(card.identity.key, project.id);
      setChoice("");
      setFeedback(`${card.identity.name} assigned to ${project.name}.`);
    }, "Assigning the session failed.");
  };
  const restoreRepoMatch = (key: string, label: string) => {
    void run(async () => {
      await clearAssignment(key);
      setFeedback(`${label} now uses its repository match.`);
    }, "Restoring the repository match failed.");
  };
  const remove = () => {
    if (!project) return;
    const rest = items.filter((p) => p.id !== project.id);
    void run(async () => {
      await deleteProject(project.id);
      load(rest[0]?.id ?? null);
      setFeedback(`${project.name} removed.`);
      if (rest[0]) setFocusProject(rest[0].id);
      else nameInput.current?.focus();
    }, "Removing the project failed.");
  };

  return (
    <dialog className="fi-manager" ref={dialog} aria-labelledby="forge-manager-title"
      onCancel={(event) => { event.preventDefault(); close(); }}>
      <header className="fi-manage-head">
        <h2 id="forge-manager-title">Manage projects</h2>
        <div className="fi-column-actions">
          <button type="button" className="fi-btn" onClick={() => { load(null); nameInput.current?.focus(); }}>
            <Icon name="plus" /> Add project
          </button>
          <button type="button" className="fi-btn fi-fold" aria-label="Close Manage projects" onClick={close}><Icon name="x" /></button>
        </div>
      </header>
      <div className="fi-manage-body">
        <nav className="fi-manage-list" aria-label="Saved projects">
          <ul ref={list}>
            {items.map((item, index) => (
              <li key={item.id}>
                <button type="button" className={`fi-project ${accentAt(index)}`} data-project={item.id}
                  aria-pressed={item.id === editing} onClick={() => { load(item.id); setFocusProject(item.id); }}>
                  <Icon name="folder" className="fi-project-icon" /> <span className="fi-project-name">{item.name}</span>
                  <span className="fi-count">{counts.byProject.get(item.id)?.regular ?? 0}</span>
                </button>
              </li>
            ))}
          </ul>
          {items.length === 0 && <p className="fi-feedback">No saved projects yet.</p>}
        </nav>
        <section className="fi-manage-editor" aria-label="Project editor">
          <div className="fi-manage-form" role="group" aria-label="Project details">
            <h3>{editing ? "Project details" : "Add project"}</h3>
            {blocked && <p role="status" className="fi-feedback">{blocked}</p>}
            <div className="fi-fields">
              <label>Project name
                <input ref={nameInput} className="fi-field" value={name} maxLength={80} aria-required="true"
                  onChange={(event) => setName(event.target.value)}
                  onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); save(); } }} />
              </label>
              <div className="fi-folder">
                <span className="fi-label" id="forge-folder-label">Git repository folder</span>
                <div className="fi-folder-row">
                  <code className="fi-field fi-folder-path" aria-labelledby="forge-folder-label" title={directory ?? undefined}>
                    {directory ?? "No folder chosen"}
                  </code>
                  <button type="button" className="fi-btn" aria-expanded={browsing} onClick={() => setBrowsing((value) => !value)}>
                    {browsing ? "Hide folders" : directory ? "Change folder" : "Choose folder"}
                  </button>
                </div>
                {browsing && (
                  <DirectoryPicker initialPath={pickerStart} disabled={!writable} allowProject={editing}
                    onChoose={(dir, defaultName) => {
                      setDirectory(dir);
                      setBrowsing(false);
                      if (!name.trim() || name === autoName) { setName(defaultName); setAutoName(defaultName); }
                    }} />
                )}
              </div>
            </div>
            {problem && <p role="alert" className="fi-feedback fi-problem">{problem}</p>}
            <div>
              <button type="button" className="fi-btn fi-primary" disabled={!canSave} onClick={save}>
                {editing ? "Save changes" : "Create project"}
              </button>
            </div>
          </div>
          {project && (
            <section className="fi-manage-section" aria-label="Session assignments">
              <h3>Session assignments <span className="fi-count">{assigned.length}</span></h3>
              <div className="fi-assigned">
                {assigned.length ? (
                  <ul>
                    {assigned.map((card) => {
                      const manual = members.get(card.identity.key)?.member.source === "manual";
                      return (
                        <li key={card.identity.key}>
                          <span>{card.identity.name}</span>
                          {card.identity.ephemeral && <span className="fi-meta">Test</span>}
                          <span className="fi-meta">{manual ? "Manual" : "Matched by repository"}</span>
                          {manual && (
                            <button type="button" className="fi-btn" disabled={!writable || busy}
                              onClick={() => restoreRepoMatch(card.identity.key, card.identity.name)}>Use repo match</button>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                ) : <p className="fi-feedback">No live sessions assigned.</p>}
              </div>
              <div className="fi-assign-row">
                <select className="fi-field" aria-label="Session to assign" value={choice} disabled={available.length === 0}
                  onChange={(event) => setChoice(event.target.value)}>
                  <option value="" disabled>{available.length ? "Choose a live session" : "No other live sessions"}</option>
                  {available.map((card) => (
                    <option key={card.identity.key} value={card.identity.key}>
                      {card.identity.name}{card.identity.ephemeral ? " (test)" : ""} · {members.get(card.identity.key)?.project.name ?? "No project"}
                    </option>
                  ))}
                </select>
                <button type="button" className="fi-btn" disabled={!choice || !writable || busy} onClick={assign}>Assign session</button>
              </div>
            </section>
          )}
        </section>
      </div>
      <footer className="fi-manage-foot">
        <span className="fi-feedback" role="status">{feedback}</span>
        <div className="fi-column-actions fi-manage-remove">
          {project && (confirming ? (
            <>
              <p className="fi-confirm-copy">
                Remove <strong>{project.name}</strong> from Command Center? Its folder, worktrees and live sessions are kept.
                Sessions it matched by repository move to No project; sessions assigned to it go back to repository matching.
              </p>
              <button type="button" className="fi-btn" onClick={() => setConfirming(false)}>Cancel</button>
              <button type="button" className="fi-btn fi-danger" disabled={!writable || busy} onClick={remove}>Remove project</button>
            </>
          ) : (
            <button type="button" className="fi-btn fi-danger" disabled={!writable} onClick={() => setConfirming(true)}>Remove project</button>
          ))}
        </div>
      </footer>
    </dialog>
  );
}
