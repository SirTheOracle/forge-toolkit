import { useState } from "react";
import { ApiProblem, createProject, deleteProject } from "../api";
import type { FleetSnapshot } from "../types";
import { STATE_WORD, statusOf } from "../inbox";
import { LOCATION_WORD, basename, projectBlocks } from "../projects";
import DirectoryPicker from "./DirectoryPicker";

interface Props {
  fleet: FleetSnapshot | null;
  selected: string | null;
  onSelect: (key: string) => void;
  /** "Start session" on a project: preselect it in the launch form and open the form. */
  onStartIn: (projectId: string) => void;
  /** Re-read the fleet after a create or delete. */
  onChanged: () => void;
}

const STATE_TEXT: Record<string, string> = {
  unseeded: "Projects have not been seeded yet; they are created from the live sessions on the first successful poll.",
  unavailable: "Projects are unavailable",
};

/** Projects and the live sessions in each (plan §3.7). Rendered always — with no session live
 * and with no project — so a project can be added and started from an empty fleet. */
export default function ProjectsPanel({ fleet, selected, onSelect, onStartIn, onChanged }: Props) {
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [autoName, setAutoName] = useState("");
  const [directory, setDirectory] = useState<string | null>(null);
  const [pickerStart, setPickerStart] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  if (!fleet) return null;
  const projects = fleet.projects;
  const { blocks, unassigned } = projectBlocks(fleet);
  const writable = fleet.mutations_enabled && projects.state !== "unavailable";

  const openAdd = (prefillName: string, prefillDirectory: string | null) => {
    setName(prefillName);
    setAutoName(prefillName);
    setDirectory(prefillDirectory);
    setPickerStart(prefillDirectory);
    setProblem(null);
    setAdding(true);
  };
  const save = async () => {
    if (!directory) return;
    setBusy(true);
    try {
      await createProject({ name: name.trim(), directory });
      setAdding(false); setName(""); setDirectory(null); setProblem(null);
      onChanged();
    } catch (e) {
      setProblem(e instanceof ApiProblem ? `${e.problem.code}: ${e.problem.detail}` : "Saving the project failed.");
    } finally { setBusy(false); }
  };
  const remove = async (id: string) => {
    setBusy(true);
    try {
      await deleteProject(id);
      setConfirming(null); setProblem(null);
      onChanged();
    } catch (e) {
      setProblem(e instanceof ApiProblem ? `${e.problem.code}: ${e.problem.detail}` : "Deleting the project failed.");
    } finally { setBusy(false); }
  };

  return (
    <section className="projects" aria-label="Projects">
      <h2 className="group-head">Projects</h2>
      {projects.state !== "ok" && (
        <p role="status" className="projects-status">
          {STATE_TEXT[projects.state] ?? projects.state}{projects.detail ? `: ${projects.detail}` : ""}
        </p>
      )}
      {blocks.map(({ project, members }) => {
        const running = members.length;
        return (
          <div key={project.id} className="project" aria-label={`Project ${project.name}`} role="group">
            <div className="project-head">
              <span className="project-name">{project.name}</span>
              <span className="project-dir" title={project.directory}>{basename(project.directory)}</span>
            </div>
            {running === 0 && <p className="project-empty">No live sessions</p>}
            {members.map(({ member, card }) => {
              const words = [card.identity.name, basename(card.identity.root), LOCATION_WORD[member.location],
                STATE_WORD[statusOf(card)]].join(" · ");
              return (
                <button key={member.session_key} type="button" className="project-member" title={card.identity.root}
                  aria-pressed={selected === member.session_key} aria-label={`Open ${words}`}
                  onClick={() => onSelect(member.session_key)}>{words}</button>
              );
            })}
            <div className="project-actions">
              <button type="button" aria-label={`Start session in ${project.name}`}
                disabled={!fleet.mutations_enabled || !project.launchable}
                title={project.launchable ? undefined : project.launch_blocker}
                onClick={() => onStartIn(project.id)}>Start session</button>
              {confirming === project.id ? (
                <span className="project-confirm">
                  <span className="confirm-text">
                    Removes it from the Command Center only. Its folder, worktrees and {running} running session{running === 1 ? "" : "s"} are left as they are.
                  </span>
                  <button type="button" aria-label={`Confirm delete ${project.name}`} disabled={busy}
                    onClick={() => { void remove(project.id); }}>Delete</button>
                  <button type="button" onClick={() => setConfirming(null)}>Cancel</button>
                </span>
              ) : (
                <button type="button" aria-label={`Delete project ${project.name}`} disabled={!writable}
                  onClick={() => setConfirming(project.id)}>Delete</button>
              )}
            </div>
          </div>
        );
      })}
      {unassigned.length > 0 && (
        <div className="project project-none" aria-label="No project" role="group">
          <div className="project-head"><span className="project-name">No project</span></div>
          {unassigned.map(({ item, card }) => (
            <div key={item.session_key} className="project-unassigned">
              <span title={card.identity.root}>{card.identity.name}</span>
              {item.in_git
                ? <button type="button" aria-label={`Save ${card.identity.name} as project`} disabled={!writable}
                    onClick={() => openAdd(item.suggested_name ?? "", item.suggested_directory)}>Save as project</button>
                : <span className="project-note">Not in a Git repository — cannot be a project.</span>}
            </div>
          ))}
        </div>
      )}
      <details className="project-add" open={adding} onToggle={(e) => setAdding((e.currentTarget as HTMLDetailsElement).open)}>
        <summary>Add project</summary>
        {adding && <>
          <label>Project name <input aria-label="Project name" value={name} onChange={(e) => setName(e.target.value)} /></label>
          <p className="project-chosen">{directory ? <>Folder: <code>{directory}</code></> : "Choose a folder below."}</p>
          <DirectoryPicker initialPath={pickerStart} disabled={!writable}
            onChoose={(dir, defaultName) => {
              setDirectory(dir);
              if (!name.trim() || name === autoName) { setName(defaultName); setAutoName(defaultName); }
            }} />
          <button type="button" disabled={!writable || busy || !directory || !name.trim()} onClick={() => { void save(); }}>Save project</button>
        </>}
      </details>
      {problem && <p role="alert">{problem}</p>}
    </section>
  );
}
