import { useEffect, useRef, useState } from "react";
import type { ProjectView } from "../types";
import type { Scope } from "../scope";
import { NO_PROJECT } from "../scope";
import { accentAt } from "../projects";
import Icon from "./Icon";

interface Props {
  projects: ProjectView[];
  scope: Scope;
  /** Check or clear one saved project. The last checked box is disabled (scope is never empty). */
  onToggle: (projectId: string, checked: boolean) => void;
  onAll: () => void;
}

/** The toolbar's Projects dropdown and the folder chips of a subset (approved mock). Escape and an
 * outside click close it; opening it from the keyboard focuses the first option. */
export default function ProjectPicker({ projects, scope, onToggle, onAll }: Props) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const allButton = useRef<HTMLButtonElement>(null);
  const fromKeyboard = useRef(false);
  const all = scope === null;
  const checked = (id: string) => all || scope.includes(id);
  const checkedCount = projects.filter((p) => checked(p.id)).length;

  useEffect(() => {
    if (!open) return;
    if (fromKeyboard.current) allButton.current?.focus();
    fromKeyboard.current = false;
    const close = (event: MouseEvent) => { if (!wrap.current?.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("click", close);
    return () => document.removeEventListener("click", close);
  }, [open]);

  return (
    <div className="fi-scope" aria-label="Project scope">
      <div className="fi-pick" ref={wrap}
        onKeyDown={(event) => { if (event.key === "Escape" && open) { setOpen(false); button.current?.focus(); } }}>
        <button ref={button} type="button" className="fi-btn" aria-controls="forge-project-options" aria-expanded={open}
          onClick={(event) => { fromKeyboard.current = event.detail === 0; setOpen((value) => !value); }}>
          <Icon name={all ? "folders" : "list-filter"} />
          {all ? <>All projects <span className="fi-count">{projects.length}</span></> : "Projects"}
          <Icon name="chevron-down" />
        </button>
        <div className="fi-pop" id="forge-project-options" role="group" aria-label="Visible projects" hidden={!open}>
          <button ref={allButton} type="button" className="fi-option fi-select-all" aria-pressed={all}
            onClick={() => { onAll(); setOpen(false); button.current?.focus(); }}>
            <Icon name={all ? "check" : "folders"} /> <span>All projects</span><span className="fi-count">{projects.length}</span>
          </button>
          {projects.map((project, index) => {
            const on = checked(project.id);
            return (
              <label key={project.id} className={`fi-option ${accentAt(index)}`}>
                <input type="checkbox" checked={on} disabled={on && checkedCount === 1}
                  onChange={(event) => onToggle(project.id, event.target.checked)} />
                <Icon name="folder" className="fi-project-icon" /> <span>{project.name}</span>
              </label>
            );
          })}
        </div>
      </div>
      {!all && (
        <div className="fi-scope fi-chips">
          {scope.includes(NO_PROJECT) && <span className="fi-chip"><Icon name="folder" />No project</span>}
          {projects.map((project, index) => scope.includes(project.id) && (
            <span key={project.id} className={`fi-chip ${accentAt(index)}`} title={project.directory}>
              <Icon name="folder" />{project.name}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
