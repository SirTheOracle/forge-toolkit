// Test-fixture sessions (cc-hide-test-sessions plan). The backend flags a session `ephemeral`
// when its root is in a system temp location; the fleet hides those by default. This is the ONE
// place they are filtered: App derives the visible fleet here and every list (inbox, projects,
// counts, default selection) reads that. Display only: direct URLs/API keep working.
import type { FleetSnapshot } from "./types";

export const SHOW_TEST_KEY = "forge-web.show-test-sessions";

export function loadShowTest(): boolean {
  try { return window.localStorage.getItem(SHOW_TEST_KEY) === "1"; } catch { return false; }
}

export function saveShowTest(show: boolean): void {
  try { window.localStorage.setItem(SHOW_TEST_KEY, show ? "1" : "0"); } catch { /* storage unavailable */ }
}

/** How many sessions in this fleet are test fixtures. */
export function testCount(fleet: FleetSnapshot | null | undefined): number {
  return (fleet?.sessions ?? []).filter((card) => card.identity.ephemeral).length;
}

/** The fleet as the lists see it: unchanged when shown (or nothing to hide), else without the
 * test sessions and without any project member / unassigned entry that names one. */
export function visibleFleet<F extends FleetSnapshot | undefined>(fleet: F, show: boolean): F {
  if (!fleet || show || testCount(fleet) === 0) return fleet;
  const hidden = new Set(fleet.sessions.filter((c) => c.identity.ephemeral).map((c) => c.identity.key));
  const projects = fleet.projects && {
    ...fleet.projects,
    items: fleet.projects.items.map((p) => ({ ...p, members: p.members.filter((m) => !hidden.has(m.session_key)) })),
    unassigned: fleet.projects.unassigned.filter((u) => !hidden.has(u.session_key)),
  };
  return { ...fleet, sessions: fleet.sessions.filter((c) => !hidden.has(c.identity.key)), projects };
}
