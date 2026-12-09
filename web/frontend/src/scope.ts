// Project scope, per-project test disclosure and panel collapse (command-center-project-inbox).
// Replaces visibility.ts. App derives everything here once: the inbox rows, the inbox's Needs-you
// count, "Send and next" and the default selection read the SCOPED rows; receipts, recovery, a
// just-launched session and the coherent detail pair read the unfiltered fleet. Display only.
import type { FleetSnapshot, ProjectMember, ProjectView, SessionCard } from "./types";

/** The "No project" scope (D5). Not a saved project: never in the picker or launch choices. */
export const NO_PROJECT = "none";
/** The disclosure key of test sessions with no proven parent project (D3 fallback). */
export const UNASSIGNED_TESTS = "unassigned";
/** null = All projects (every saved project plus No project). Otherwise project ids / NO_PROJECT. */
export type Scope = string[] | null;
/** true = collapsed. Presentation state only. */
export interface Panels { projects: boolean; sessions: boolean }

// D10: saved across visits by project id. The inbox filter and the selection are not saved here.
export const SCOPE_KEY = "forge-web.project-scope";
export const TESTS_KEY = "forge-web.test-sessions-shown";
export const PANELS_KEY = "forge-web.collapsed-panels";

function read<T>(key: string, fallback: T, valid: (value: unknown) => boolean): T {
  try {
    const value: unknown = JSON.parse(window.localStorage.getItem(key) ?? "null");
    return valid(value) ? (value as T) : fallback;
  } catch { return fallback; }
}
function write(key: string, value: unknown): void {
  try { window.localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage unavailable */ }
}
const isIds = (value: unknown) => Array.isArray(value) && value.every((v) => typeof v === "string");

export const loadScope = (): Scope => read<Scope>(SCOPE_KEY, null, (v) => v === null || (isIds(v) && (v as string[]).length > 0));
export const saveScope = (scope: Scope) => write(SCOPE_KEY, scope);
export const loadTests = (): string[] => read<string[]>(TESTS_KEY, [], isIds);
export const saveTests = (tests: string[]) => write(TESTS_KEY, tests);
export const loadPanels = (): Panels => read<Panels>(PANELS_KEY, { projects: false, sessions: false },
  (v) => typeof v === "object" && v !== null && typeof (v as Panels).projects === "boolean"
    && typeof (v as Panels).sessions === "boolean");
export const savePanels = (panels: Panels) => write(PANELS_KEY, panels);

export interface Membership { project: ProjectView; member: ProjectMember }

/** Session handle -> its project (server authority: manual, repository or stamped test parent). */
export function memberships(fleet: FleetSnapshot | null | undefined): Map<string, Membership> {
  const out = new Map<string, Membership>();
  for (const project of fleet?.projects?.items ?? []) {
    for (const member of project.members) out.set(member.session_key, { project, member });
  }
  return out;
}

/** Every saved project selected is All projects (the mock's rule); otherwise the ids as given. */
export function normalizeScope(next: string[], items: ProjectView[]): Scope {
  if (next.length === 0) return null;
  return items.length > 0 && items.every((p) => next.includes(p.id)) ? null : next;
}

/** Drop ids of projects that no longer exist (D10). Only an OK store reconciles, so a transient
 * collection or store failure keeps the saved preference. Same reference when nothing changed.
 * Never re-folds a surviving scope into All projects: that fold is a picker-selection rule
 * (normalizeScope), not an invariant of a saved scope — otherwise an explicit single-project
 * scope would un-persist across a reload whenever it happens to be the only saved project. */
export function reconcileScope(scope: Scope, fleet: FleetSnapshot | null | undefined): Scope {
  if (scope === null || !fleet || fleet.projects?.state !== "ok") return scope;
  const known = new Set(fleet.projects.items.map((p) => p.id));
  const kept = scope.filter((id) => id === NO_PROJECT || known.has(id));
  if (kept.length === scope.length) return scope;
  return kept.length > 0 ? kept : null;
}

export function reconcileTests(tests: string[], fleet: FleetSnapshot | null | undefined): string[] {
  if (!fleet || fleet.projects?.state !== "ok") return tests;
  const known = new Set([UNASSIGNED_TESTS, ...fleet.projects.items.map((p) => p.id)]);
  const kept = tests.filter((id) => known.has(id));
  return kept.length === tests.length ? tests : kept;
}

/** A test session is shown only once its parent's (or the unassigned) disclosure is open. */
export function testShown(card: SessionCard, membership: Membership | undefined, tests: ReadonlySet<string>): boolean {
  if (!card.identity.ephemeral) return true;
  return tests.has(membership ? membership.project.id : UNASSIGNED_TESTS);
}

/** Is this session in the inbox under `scope` (tests also need their disclosure)? */
export function inScope(card: SessionCard, membership: Membership | undefined, scope: Scope, tests: ReadonlySet<string>): boolean {
  if (!testShown(card, membership, tests)) return false;
  if (scope === null) return true;
  return scope.includes(membership ? membership.project.id : NO_PROJECT);
}

/** The fleet with undisclosed test sessions removed: what the coherent detail pair reads, so a
 * hidden test session is never fetched (as before) and a scope change never re-pairs. */
export function withDisclosedTests<F extends FleetSnapshot | undefined>(fleet: F, members: Map<string, Membership>,
  tests: ReadonlySet<string>): F {
  if (!fleet || !fleet.sessions.some((card) => card.identity.ephemeral)) return fleet;
  return { ...fleet, sessions: fleet.sessions.filter((card) => testShown(card, members.get(card.identity.key), tests)) };
}

export interface Counts { regular: number; tests: number }

/** Rail counts: each project's regular live sessions, its test sessions, and the same for No
 * project (tests there are the ones without a proven parent). */
export function projectCounts(fleet: FleetSnapshot | null | undefined): { byProject: Map<string, Counts>; none: Counts } {
  const members = memberships(fleet);
  const byProject = new Map<string, Counts>((fleet?.projects?.items ?? []).map((p) => [p.id, { regular: 0, tests: 0 }]));
  const none: Counts = { regular: 0, tests: 0 };
  for (const card of fleet?.sessions ?? []) {
    const counts = byProject.get(members.get(card.identity.key)?.project.id ?? "") ?? none;
    if (card.identity.ephemeral) counts.tests += 1;
    else counts.regular += 1;
  }
  return { byProject, none };
}
