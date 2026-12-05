import { useEffect, useState } from "react";
import { resolveTarget } from "../session";
import type { SessionDetailView } from "../types";

/** sessionStorage key: draft key → the object_key of an ask chosen explicitly (plan §3.5 rule 3).
 * Nothing but an explicit choice ever writes an ask key here. */
export const TARGETS_KEY = "forge-web.draft-targets";

export function loadTargets(): Record<string, string> {
  try {
    const value: unknown = JSON.parse(window.sessionStorage.getItem(TARGETS_KEY) || "{}");
    return value && typeof value === "object" ? value as Record<string, string> : {};
  } catch {
    return {};
  }
}

export function saveTargets(targets: Record<string, string>): void {
  try { window.sessionStorage.setItem(TARGETS_KEY, JSON.stringify(targets)); } catch { /* storage unavailable */ }
}

/**
 * Plan §3.5. The target is a plain message unless an actionable ask was chosen explicitly (C13).
 * A stored choice whose ask is no longer actionable is deleted and resolves to a message, never
 * to another ask, with a one-line notice until the next edit or send (rule 6).
 */
export function useReplyTarget(detail: SessionDetailView, chosen: string | undefined, setChosen: (askKey: string | undefined) => void) {
  const { target, vanished } = resolveTarget(detail, chosen);
  const [notice, setNotice] = useState(false);
  useEffect(() => {
    if (!vanished) return;
    setChosen(undefined);
    setNotice(true);
  }, [vanished, setChosen]);
  return {
    target,
    notice,
    dismiss: () => setNotice(false),
    choose: (askKey: string | undefined) => { setNotice(false); setChosen(askKey); },
  };
}
