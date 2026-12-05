import type { ReactNode } from "react";
import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../api";
import { makeCard, makeDetail, makeFleet } from "../test-fixtures";
import type { FleetSnapshot } from "../types";
import { DETAIL_SETTLE_MS, useSessionDetails } from "./useSessionDetails";

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof api>("../api");
  return { ...actual, getSession: vi.fn() };
});

function setup(initial: FleetSnapshot) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  const hook = renderHook(({ fleet, selected }: { fleet: FleetSnapshot; selected: string | null }) =>
    useSessionDetails(fleet, selected), { wrapper, initialProps: { fleet: initial, selected: null as string | null } });
  return { ...hook, client };
}

const fleetAt = (revision: number, instance = "i1", keys = ["a", "b"]) =>
  makeFleet(keys.map((key) => makeCard(key)), { revision, server_instance: instance });

describe("useSessionDetails", () => {
  let revision = 1;
  beforeEach(() => {
    revision = 1;
    vi.mocked(api.getSession).mockReset();
    vi.mocked(api.getSession).mockImplementation(async (key) => makeDetail(key, { revision }));
  });
  afterEach(() => { vi.useRealTimers(); });

  it("reads every live session's detail and refetches only when the fleet revision advances", async () => {
    const { result, rerender } = setup(fleetAt(1));
    await waitFor(() => expect(result.current.settled?.details.b?.revision).toBe(1));
    expect(vi.mocked(api.getSession).mock.calls.map((call) => call[0]).sort()).toEqual(["a", "b"]);
    rerender({ fleet: fleetAt(1), selected: null });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(api.getSession).toHaveBeenCalledTimes(2);
    revision = 2;
    rerender({ fleet: fleetAt(2), selected: null });
    await waitFor(() => expect(api.getSession).toHaveBeenCalledTimes(4));
  });

  it("keeps the previous pair until every live detail reaches the new revision", async () => {
    const { result, rerender } = setup(fleetAt(1));
    await waitFor(() => expect(result.current.settled?.fleet.revision).toBe(1));
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => { release = resolve; });
    vi.mocked(api.getSession).mockImplementation(async (key) => {
      if (key === "b") await gate;
      return makeDetail(key, { revision: 2 });
    });
    rerender({ fleet: fleetAt(2), selected: null });
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(result.current.settled?.fleet.revision).toBe(1);
    release();
    await waitFor(() => expect(result.current.settled?.fleet.revision).toBe(2));
    expect(result.current.settled?.details.a?.revision).toBe(2);
    expect(result.current.settled?.details.b?.revision).toBe(2);
  });

  it("settles an errored detail as undefined", async () => {
    vi.mocked(api.getSession).mockImplementation(async (key) => {
      if (key === "b") throw new Error("down");
      return makeDetail(key, { revision: 1 });
    });
    const { result } = setup(fleetAt(1));
    await waitFor(() => expect(result.current.settled).not.toBeNull());
    expect(result.current.settled?.details.a?.revision).toBe(1);
    expect(result.current.settled?.details.b).toBeUndefined();
  });

  it("after the settle timeout keeps only details at or above the fleet revision", async () => {
    vi.mocked(api.getSession).mockImplementation(async (key) => makeDetail(key, { revision: key === "a" ? 3 : 2 }));
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { result } = setup(fleetAt(3));
    await waitFor(() => expect(api.getSession).toHaveBeenCalledTimes(2));
    await act(async () => { await Promise.resolve(); });
    expect(result.current.settled).toBeNull();
    expect(DETAIL_SETTLE_MS).toBe(5000);                                     // plan §3.1: 5 s
    await act(async () => { vi.advanceTimersByTime(DETAIL_SETTLE_MS - 300); });
    expect(result.current.settled).toBeNull();                               // not before the bound
    await act(async () => { vi.advanceTimersByTime(310); });
    await waitFor(() => expect(result.current.settled).not.toBeNull());
    expect(result.current.settled?.details.a?.revision).toBe(3);
    expect(result.current.settled?.details.b).toBeUndefined();
  });

  // The backend bumps the revision on every 2 s tick (collector.py FAST_TICK_S), and the App polls
  // the fleet every 2 s, so a new revision arrives faster than DETAIL_SETTLE_MS.
  function everyTwoSeconds(rerender: (props: { fleet: FleetSnapshot; selected: string | null }) => void, bump: () => number) {
    return async () => {
      await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
      rerender({ fleet: fleetAt(bump()), selected: null });
    };
  }

  it("settles within DETAIL_SETTLE_MS even when a new revision arrives every 2 s and no read returns", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: false });
    vi.mocked(api.getSession).mockImplementation(() => new Promise(() => undefined));   // never returns
    let current = 1;
    const { result, rerender } = setup(fleetAt(1));
    const tick = everyTwoSeconds(rerender, () => (current += 1));
    await tick(); await tick();                                              // 4 s, two new revisions
    expect(result.current.settled).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(DETAIL_SETTLE_MS - 4000 + 10); });
    expect(result.current.settled?.fleet.revision).toBe(3);                  // the 5 s bound held
    expect(result.current.settled?.details.a).toBeUndefined();               // card-only classification
  });

  it("lets a read slower than one revision land instead of cancelling it", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: false });
    let current = 1;
    let latency = 0;
    // Like the backend, a read reports the revision current when it is served.
    vi.mocked(api.getSession).mockImplementation(async (key) => {
      if (latency) await new Promise((resolve) => setTimeout(resolve, latency));
      return makeDetail(key, { revision: current });
    });
    const { result, rerender } = setup(fleetAt(1));
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    expect(result.current.settled?.details.a?.revision).toBe(1);             // fast reads settle at once
    latency = 3000;                                                          // now every read takes 3 s
    const tick = everyTwoSeconds(rerender, () => (current += 1));
    await tick();                                                            // 2 s: revision 2, reads start
    await tick();                                                            // 4 s: revision 3, reads still in flight
    await act(async () => { await vi.advanceTimersByTimeAsync(1010); });     // 5 s: the 2 s reads land
    // Had revision 3 cancelled them, nothing would have landed, and the 5 s bound (anchored at 2 s)
    // would not yet have fired either.
    expect(result.current.settled?.fleet.revision).toBe(3);
    expect(result.current.settled?.details.a?.revision).toBe(3);
    expect(result.current.settled?.details.b?.revision).toBe(3);
  });

  it("discards every cached detail of the previous server instance", async () => {
    revision = 7;
    const { result, rerender, client } = setup(fleetAt(7, "old"));
    await waitFor(() => expect(result.current.settled?.fleet.server_instance).toBe("old"));
    revision = 0;
    rerender({ fleet: fleetAt(0, "new"), selected: null });
    await waitFor(() => expect(result.current.settled?.fleet.server_instance).toBe("new"));
    expect(client.getQueryCache().findAll({ queryKey: ["session"] }).every((query) => query.queryKey[2] === "new")).toBe(true);
    expect(result.current.settled?.details.a?.revision).toBe(0);
  });

  it("also reads the selected session when it has left the fleet, and reports its error", async () => {
    vi.mocked(api.getSession).mockImplementation(async (key) => {
      if (key === "gone") throw new api.ApiProblem(404, { code: "not_found", detail: "gone", revision: null, current_object_key: null });
      return makeDetail(key);
    });
    const { result, rerender } = setup(fleetAt(1));
    rerender({ fleet: fleetAt(1), selected: "gone" });
    await waitFor(() => expect(result.current.selectedIsError).toBe(true));
    expect(result.current.selectedError).toBeInstanceOf(api.ApiProblem);
  });
});
