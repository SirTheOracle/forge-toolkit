import { useEffect, useMemo, useRef, useState } from "react";
import { useQueries, useQueryClient } from "@tanstack/react-query";
import { getSession } from "../api";
import { pairDetail } from "../inbox";
import type { FleetSnapshot, SessionDetailView } from "../types";

/** How long the inbox keeps the previous coherent pair while details catch up (plan §3.1). */
export const DETAIL_SETTLE_MS = 5000;

export interface SettledPair {
  fleet: FleetSnapshot;
  details: Record<string, SessionDetailView | undefined>;
}

/**
 * Plan §3.1. One detail query per live session (plus the selected key, so the 404 for a departed
 * session still shows). Queries have no interval: they are refetched when fleet.revision
 * advances, so a detail is always requested after the fleet it will be paired with. The query
 * key carries the server instance, so after a backend restart no detail from the old instance
 * is ever paired with the new instance's revisions; the old instance's queries are removed.
 *
 * `settled` is replaced only by a coherent pair: the new fleet with every live key's detail at
 * revision >= fleet.revision (or errored → undefined), or after DETAIL_SETTLE_MS with only the
 * details that qualify.
 */
export function useSessionDetails(fleet: FleetSnapshot | undefined, selected: string | null) {
  const client = useQueryClient();
  const instance = fleet?.server_instance ?? "";
  const liveKeys = useMemo(() => fleet?.sessions.map((card) => card.identity.key) ?? [], [fleet]);
  const keys = useMemo(
    () => [...new Set([...liveKeys, ...(selected ? [selected] : [])])].sort(),
    [liveKeys, selected],
  );
  const results = useQueries({
    queries: keys.map((key) => ({
      queryKey: ["session", key, instance] as const,
      queryFn: () => getSession(key),
      enabled: Boolean(fleet),
      retry: false,
      refetchInterval: false as const,
      refetchOnWindowFocus: false,
    })),
  });

  // Backend restart: drop every detail read from the previous instance.
  useEffect(() => {
    if (!instance) return;
    client.removeQueries({ queryKey: ["session"], predicate: (query) => query.queryKey[2] !== instance });
  }, [client, instance]);

  // A new fleet revision: read every detail again, after the fleet.
  const seenRevision = useRef<string | null>(null);
  const revisionKey = fleet ? `${instance}:${fleet.revision}` : null;
  useEffect(() => {
    if (!revisionKey) return;
    const first = seenRevision.current === null;
    seenRevision.current = revisionKey;
    if (first) return;                         // the queries' own mount fetch serves the first fleet
    // The backend bumps the revision on every 2 s tick. A read still in flight is left to land
    // (pairDetail discards it if it is older); cancelling it would mean a read slower than one
    // tick never lands at all.
    void client.refetchQueries({ queryKey: ["session"], type: "active" }, { cancelRefetch: false });
  }, [client, revisionKey]);

  const [settled, setSettled] = useState<SettledPair | null>(null);
  // Start of the current unsettled period: the first fleet not yet settled. A later revision does
  // NOT restart it, so DETAIL_SETTLE_MS bounds the wait even though revisions arrive every tick.
  const unsettledSince = useRef<number | null>(null);
  // The revision `settled` was last set for by the timeout; only a complete pair replaces it.
  const timedOutFor = useRef<string | null>(null);
  const signature = results.map((r) => `${r.data?.revision ?? "-"}:${r.status}:${r.isFetching ? 1 : 0}`).join("|");
  useEffect(() => {
    if (!fleet || !revisionKey) return;
    const resultFor = (key: string) => results[keys.indexOf(key)];
    const pair = (): SettledPair => ({
      fleet,
      details: Object.fromEntries(fleet.sessions.map((card) =>
        [card.identity.key, pairDetail(card, fleet.revision, resultFor(card.identity.key)?.data)])),
    });
    const ready = liveKeys.every((key) => {
      const result = resultFor(key);
      if (!result) return false;
      if (result.data && result.data.revision >= fleet.revision) return true;
      return result.isError && !result.isFetching;
    });
    if (ready) {
      unsettledSince.current = null;
      timedOutFor.current = null;
      setSettled(pair());
      return;
    }
    if (timedOutFor.current === revisionKey) return;   // this revision already settled by timeout
    if (unsettledSince.current === null) unsettledSince.current = Date.now();
    const wait = Math.max(0, DETAIL_SETTLE_MS - (Date.now() - unsettledSince.current));
    const timer = window.setTimeout(() => {
      unsettledSince.current = null;
      timedOutFor.current = revisionKey;
      setSettled(pair());
    }, wait);
    return () => window.clearTimeout(timer);
    // `results` changes identity every render; `signature` captures what matters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fleet, revisionKey, signature, keys, liveKeys]);

  const selectedResult = selected ? results[keys.indexOf(selected)] : undefined;
  return {
    settled,
    selectedDetail: selectedResult?.data,
    selectedError: selectedResult?.error ?? null,
    selectedIsError: Boolean(selectedResult?.isError),
  };
}
