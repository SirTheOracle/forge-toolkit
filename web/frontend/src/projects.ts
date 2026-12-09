// Pure helpers for the Projects panel (command-center-project-sessions plan §3.7).
import type { FleetSnapshot, ProjectMember, ProjectView, SessionCard, UnassignedSession } from "./types";

/** How a member's root relates to its repository, in the panel's words. */
export const LOCATION_WORD: Record<ProjectMember["location"], string> = {
  root: "project root",
  worktree: "worktree",
  other: "subfolder",
};

/** Session handle → the name of the project it belongs to (members only). */
export function projectNames(fleet: FleetSnapshot | null | undefined): Record<string, string> {
  const out: Record<string, string> = {};
  for (const project of fleet?.projects?.items ?? []) {
    for (const member of project.members) out[member.session_key] = project.name;
  }
  return out;
}

export interface MemberRow { member: ProjectMember; card: SessionCard }
export interface ProjectBlock { project: ProjectView; members: MemberRow[] }
export interface UnassignedRow { item: UnassignedSession; card: SessionCard }

/** Projects with their live member cards in fleet order, and the "No project" sessions.
 * A member or unassigned entry whose card is not in this fleet is dropped (stale handle). */
export function projectBlocks(fleet: FleetSnapshot | null | undefined): { blocks: ProjectBlock[]; unassigned: UnassignedRow[] } {
  const cards = new Map((fleet?.sessions ?? []).map((card) => [card.identity.key, card] as const));
  const blocks = (fleet?.projects?.items ?? []).map((project) => ({
    project,
    members: project.members.flatMap((member) => {
      const card = cards.get(member.session_key);
      return card ? [{ member, card }] : [];
    }),
  }));
  const unassigned = (fleet?.projects?.unassigned ?? []).flatMap((item) => {
    const card = cards.get(item.session_key);
    return card ? [{ item, card }] : [];
  });
  return { blocks, unassigned };
}

/** The approved mock's five project accents, assigned in saved-list order and repeating. */
export const ACCENT_CLASSES = ["fi-blue", "fi-purple", "fi-green", "fi-amber", "fi-pink"] as const;
export const accentAt = (index: number): string => ACCENT_CLASSES[index % ACCENT_CLASSES.length]!;
/** One project's accent class, the same on its folder, chip and session badge ("" = none). */
export function accentFor(items: ProjectView[], projectId: string | null | undefined): string {
  const index = projectId ? items.findIndex((p) => p.id === projectId) : -1;
  return index < 0 ? "" : accentAt(index);
}

/** The last path component, for compact display (the full path goes in `title`). */
export function basename(path: string): string {
  const trimmed = path.replace(/\/+$/, "");
  return trimmed.slice(trimmed.lastIndexOf("/") + 1) || path;
}
