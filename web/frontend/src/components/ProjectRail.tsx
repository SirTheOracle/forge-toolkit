import type { FleetSnapshot } from "../types";
import type { Scope } from "../scope";
import { NO_PROJECT, UNASSIGNED_TESTS, projectCounts } from "../scope";
import { accentAt } from "../projects";
import Icon from "./Icon";

interface Props {
  /** The UNFILTERED fleet: hidden test sessions still count. */
  fleet: FleetSnapshot | null;
  scope: Scope;
  tests: ReadonlySet<string>;
  /** Scope to one project, NO_PROJECT, or (null) All projects. */
  onOnly: (projectId: string | null) => void;
  /** Toggle one parent's test-session disclosure (UNASSIGNED_TESTS for the unowned ones). */
  onTests: (projectId: string) => void;
  onManage: (entry: HTMLElement) => void;
  onAdd: (entry: HTMLElement) => void;
}

const STATE_TEXT: Record<string, string> = {
  unseeded: "Projects have not been seeded yet; they are created from the live sessions on the first successful poll.",
  unavailable: "Projects are unavailable",
};

/** The compact project rail: every saved project (zero sessions included) with its regular
 * live-session count and, under it, its Test sessions (N); No project at the foot of the
 * all-projects view (D5); Manage projects and Add project. No session rows, paths or buttons
 * on an ordinary project row. */
export default function ProjectRail({ fleet, scope, tests, onOnly, onTests, onManage, onAdd }: Props) {
  const items = fleet?.projects?.items ?? [];
  const counts = projectCounts(fleet);
  const only = (id: string) => scope !== null && scope.length === 1 && scope[0] === id;
  const state = fleet?.projects?.state;
  return (
    <>
      {fleet && state !== "ok" && (
        <p role="status" className="projects-status">
          {STATE_TEXT[state ?? ""] ?? state}{fleet.projects.detail ? `: ${fleet.projects.detail}` : ""}
        </p>
      )}
      <ul className="fi-projects">
        <li>
          <button type="button" className="fi-project" aria-pressed={scope === null} onClick={() => onOnly(null)}>
            <Icon name="folders" /> <span>All projects</span><span className="fi-count">{items.length}</span>
          </button>
        </li>
        {items.map((project, index) => {
          const count = counts.byProject.get(project.id) ?? { regular: 0, tests: 0 };
          return (
            <li key={project.id} className={accentAt(index)}>
              <button type="button" className="fi-project" aria-pressed={only(project.id)} aria-label={`Show only ${project.name}`}
                onClick={() => onOnly(project.id)}>
                <Icon name="folder" className="fi-project-icon" /> <span className="fi-project-name">{project.name}</span>
                <span className="fi-count">{count.regular}</span>
              </button>
              {count.tests > 0 && (
                <button type="button" className="fi-test" aria-pressed={tests.has(project.id)} aria-controls="forge-session-list"
                  onClick={() => onTests(project.id)}>
                  <Icon name="chevron-right" /> Test sessions ({count.tests})
                </button>
              )}
            </li>
          );
        })}
        {(scope === null || scope.includes(NO_PROJECT)) && (
          <li className="fi-none">
            <button type="button" className="fi-project" aria-pressed={only(NO_PROJECT)} aria-label="Show only sessions with no project"
              onClick={() => onOnly(NO_PROJECT)}>
              <Icon name="folder" className="fi-project-icon" /> <span className="fi-project-name">No project</span>
              <span className="fi-count">{counts.none.regular}</span>
            </button>
            {counts.none.tests > 0 && (
              <button type="button" className="fi-test" aria-pressed={tests.has(UNASSIGNED_TESTS)} aria-controls="forge-session-list"
                onClick={() => onTests(UNASSIGNED_TESTS)}>
                <Icon name="chevron-right" /> Unassigned test sessions ({counts.none.tests})
              </button>
            )}
          </li>
        )}
      </ul>
      <div className="fi-rail-actions" aria-label="Project management">
        <button type="button" className="fi-project" aria-haspopup="dialog" onClick={(event) => onManage(event.currentTarget)}>
          <Icon name="settings" /> Manage projects
        </button>
        <button type="button" className="fi-project" aria-haspopup="dialog" onClick={(event) => onAdd(event.currentTarget)}>
          <Icon name="plus" /> Add project
        </button>
      </div>
    </>
  );
}
