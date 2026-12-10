import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import {
  CANDIDATES_PER_REQUEST, NOT_CONFIRMED, SERVER_RESTARTED, createPathResolver, isPathCandidate, openLink, splitLinks,
  trimTrailing, wholeLink,
} from "./links";
import type { LinkPiece } from "./links";
import type { OperationReceipt } from "./types";

vi.mock("./api", async () => {
  const actual = await vi.importActual<typeof api>("./api");
  return { ...actual, checkLinks: vi.fn(), postOpenLink: vi.fn(), getOperation: vi.fn() };
});

const joined = (pieces: LinkPiece[]) => pieces.map((p) => (typeof p === "string" ? p : p.text)).join("");
const targets = (text: string) => splitLinks(text).filter((p): p is Exclude<LinkPiece, string> => typeof p !== "string");

describe("splitLinks", () => {
  it("never drops or reorders text", () => {
    for (const text of [
      "See https://example.com/a?b=1. and (https://x.test/p) then web/backend/app.py:12, ok?",
      "  leading\n\nand trailing  \t", "and/or 1/2 ~/notes/ /tmp /", "", "no links at all",
      "\"quoted /etc/hosts\" [web/x.py] {~/a/b}",
    ]) expect(joined(splitLinks(text))).toBe(text);
  });

  it("keeps trailing sentence punctuation and unbalanced brackets outside a URL", () => {
    expect(targets("See https://example.com/a?b=1.")).toEqual([{ kind: "url", text: "https://example.com/a?b=1" }]);
    expect(targets("(see https://x.test/p)")).toEqual([{ kind: "url", text: "https://x.test/p" }]);
    expect(targets("https://en.wikipedia.org/wiki/Foo_(bar), next")).toEqual(
      [{ kind: "url", text: "https://en.wikipedia.org/wiki/Foo_(bar)" }]);
    expect(targets("\"https://x.test/q\"!")).toEqual([{ kind: "url", text: "https://x.test/q" }]);
    expect(targets("http://127.0.0.1:58730/;")).toEqual([{ kind: "url", text: "http://127.0.0.1:58730/" }]);
  });

  it("does not link non-http schemes or a bare scheme", () => {
    expect(targets("file:///etc/passwd javascript:alert(1) ftp://x.test vscode://file/x")
      .filter((t) => t.kind === "url")).toEqual([]);
    expect(targets("https:// alone")).toEqual([]);
  });

  it("finds absolute, home and relative path candidates, keeping a :line suffix", () => {
    expect(targets("open /Users/me/proj, ~/notes/todo.md and web/backend/app.py:12:4.")).toEqual([
      { kind: "path", text: "/Users/me/proj" }, { kind: "path", text: "~/notes/todo.md" },
      { kind: "path", text: "web/backend/app.py:12:4" }]);
    expect(targets("(see web/frontend/src)")).toEqual([{ kind: "path", text: "web/frontend/src" }]);
  });

  it("offers slash phrases to the backend but never bare names, flags or lone slashes", () => {
    expect(targets("and/or")).toEqual([{ kind: "path", text: "and/or" }]);      // the backend says no
    expect(targets("README.md / -rf/x ~user/x src/**/*.ts a`b/c")).toEqual([]);
  });
});

describe("candidate helpers", () => {
  it("trimTrailing keeps balanced brackets and a line number", () => {
    expect(trimTrailing("a/b.py:12,")).toBe("a/b.py:12");
    expect(trimTrailing("a/b.py:")).toBe("a/b.py");
    expect(trimTrailing("f(x)")).toBe("f(x)");
    expect(trimTrailing("x)")).toBe("x");
  });

  it("isPathCandidate bounds length and refuses whitespace", () => {
    expect(isPathCandidate("a/" + "b".repeat(2000))).toBe(false);
    expect(isPathCandidate("a /b")).toBe(false);
    expect(isPathCandidate("~/")).toBe(false);
    expect(isPathCandidate("//")).toBe(false);
  });

  it("wholeLink accepts a code span only when it is one target", () => {
    expect(wholeLink("web/backend/app.py")).toEqual({ kind: "path", text: "web/backend/app.py" });
    expect(wholeLink("https://x.test/a")).toEqual({ kind: "url", text: "https://x.test/a" });
    expect(wholeLink("open -R web/x.py")).toBeNull();
    expect(wholeLink("abc123")).toBeNull();
  });
});

describe("createPathResolver", () => {
  it("coalesces calls into one request, then caches", async () => {
    const check = vi.fn(async (names: string[]) => Object.fromEntries(names.map((n) => [n, n === "and/or" ? null : "file" as const])));
    const r = createPathResolver(check, 5);
    await Promise.all([r.resolve(["a/b", "and/or"]), r.resolve(["a/b", "c/d"]), r.resolve(["c/d"])]);
    expect(check).toHaveBeenCalledTimes(1);
    expect(check.mock.calls[0]![0]).toEqual(["a/b", "and/or", "c/d"]);
    expect(r.known("a/b")).toBe("file");
    expect(r.known("and/or")).toBeNull();
    expect(r.known("x/y")).toBeUndefined();
    await r.resolve(["a/b", "and/or", "c/d"]);
    expect(check).toHaveBeenCalledTimes(1);
  });

  it("chunks at the backend's per-request cap and skips over-long candidates", async () => {
    const check = vi.fn(async (names: string[]) => Object.fromEntries(names.map((n) => [n, null])));
    const r = createPathResolver(check, 0);
    const names = Array.from({ length: CANDIDATES_PER_REQUEST * 2 + 2 }, (_, i) => `d/${i}`);
    await r.resolve([...names, "x/" + "y".repeat(2000)]);
    expect(check.mock.calls.map((c) => c[0].length)).toEqual([CANDIDATES_PER_REQUEST, CANDIDATES_PER_REQUEST, 2]);
  });

  it("never re-sends a candidate that is already in flight", async () => {
    let release: () => void = () => undefined;
    const check = vi.fn((names: string[]) => new Promise<Record<string, "file" | null>>((done) => {
      release = () => done(Object.fromEntries(names.map((n) => [n, "file" as const])));
    }));
    const r = createPathResolver(check, 0);
    const first = r.resolve(["a/b"]);
    await new Promise((t) => setTimeout(t, 5));                 // the batch has been sent
    const second = r.resolve(["a/b", "a/b"]);
    expect(check).toHaveBeenCalledTimes(1);
    release();
    await Promise.all([first, second]);
    expect(check).toHaveBeenCalledTimes(1);
    expect(r.known("a/b")).toBe("file");
  });

  it("caches nothing when the request fails, and does not throw", async () => {
    const check = vi.fn(async () => { throw new TypeError("offline"); });
    const r = createPathResolver(check, 0);
    await expect(r.resolve(["a/b"])).resolves.toBeUndefined();
    expect(r.known("a/b")).toBeUndefined();
  });
});

describe("openLink", () => {
  const NO_INSTANCE = { revision: 1, serverInstance: null };
  const receipt = (over: Partial<OperationReceipt>): OperationReceipt => ({
    operation_id: "i:1", server_instance: "i", request_id: "r", session_key: "s-1", action: "open-link",
    state: "exited", duplicate: false, created_at: "t", finished_at: "t", rc: 0, summary: "Shown in Finder.",
    stdout: "", stderr: "", truncated_output: false,
    components: { recorded: null, delivered: true, cleanup: null, lock_release_state: null, finalize: null,
      park_result: null, spawn_result: null, ack_outcome: null, ack_applied_count: null, offers_redispatch: false },
    uncertainty: "", ...over });

  beforeEach(() => { vi.mocked(api.postOpenLink).mockReset(); vi.mocked(api.getOperation).mockReset(); });

  it("posts kind, text, revision, server instance and a request id, then polls the receipt", async () => {
    vi.mocked(api.postOpenLink).mockResolvedValue(receipt({ state: "queued", rc: null }));
    vi.mocked(api.getOperation).mockResolvedValueOnce(receipt({ state: "running", rc: null }))
      .mockResolvedValueOnce(receipt({}));
    await expect(openLink("s-1", { kind: "path", text: "web/x.py:3" }, { revision: 7, serverInstance: "inst-1" }, { pollMs: 0 }))
      .resolves.toBeNull();
    expect(api.postOpenLink).toHaveBeenCalledWith("s-1", expect.objectContaining({
      kind: "path", target: "web/x.py:3", revision: 7, expected_server_instance: "inst-1",
      request_id: expect.any(String) }));
    expect(api.getOperation).toHaveBeenCalledTimes(2);
  });

  it("returns the refusal detail, a failed receipt's summary, or a network message", async () => {
    vi.mocked(api.postOpenLink).mockRejectedValueOnce(new api.ApiProblem(422, {
      code: "link_refused", detail: "Only http and https links can be opened.", revision: null, current_object_key: null }));
    await expect(openLink("s-1", { kind: "url", text: "https://x.test" }, NO_INSTANCE, { pollMs: 0 })).resolves.toBe(
      "Only http and https links can be opened.");
    vi.mocked(api.postOpenLink).mockResolvedValueOnce(receipt({ rc: 1, summary: "It could not be opened (rc 1)." }));
    await expect(openLink("s-1", { kind: "url", text: "https://x.test" }, NO_INSTANCE, { pollMs: 0 })).resolves.toBe(
      "It could not be opened (rc 1).");
    vi.mocked(api.postOpenLink).mockRejectedValueOnce(new TypeError("Failed to fetch"));
    await expect(openLink("s-1", { kind: "url", text: "https://x.test" }, NO_INSTANCE, { pollMs: 0 })).resolves.toMatch(/could not be reached/);
    expect(vi.mocked(api.postOpenLink).mock.calls[0]![1].expected_server_instance).toBeNull();   // null, never ""
    vi.mocked(api.postOpenLink).mockRejectedValueOnce(new api.ApiProblem(409, {
      code: "request_id_conflict", detail: "Server restarted; outcome uncertain.", revision: null, current_object_key: null }));
    await expect(openLink("s-1", { kind: "url", text: "https://x.test" }, NO_INSTANCE, { pollMs: 0 })).resolves.toBe(SERVER_RESTARTED);
  });

  it("keeps following a running receipt, says it is slow once, and reports 'not confirmed' at the cap", async () => {
    vi.mocked(api.postOpenLink).mockResolvedValue(receipt({ state: "queued", rc: null }));
    vi.mocked(api.getOperation).mockResolvedValue(receipt({ state: "running", rc: null }));
    const onSlow = vi.fn();
    await expect(openLink("s-1", { kind: "url", text: "https://x.test" }, NO_INSTANCE,
      { pollMs: 0, slowAfter: 2, maxPolls: 5, onSlow })).resolves.toBe(NOT_CONFIRMED);
    expect(api.getOperation).toHaveBeenCalledTimes(5);
    expect(onSlow).toHaveBeenCalledTimes(1);
  });

  it("a failed read of the receipt is 'not confirmed', not success", async () => {
    vi.mocked(api.postOpenLink).mockResolvedValue(receipt({ state: "running", rc: null }));
    vi.mocked(api.getOperation).mockRejectedValue(new TypeError("Failed to fetch"));
    await expect(openLink("s-1", { kind: "url", text: "https://x.test" }, NO_INSTANCE, { pollMs: 0 })).resolves.toBe(NOT_CONFIRMED);
  });
});
