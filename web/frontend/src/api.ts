import type {
  DirectoryListing,
  DormantSessions,
  EndPreview,
  FleetSnapshot,
  LinkCheckResponse,
  OperationReceipt,
  Problem,
  ProjectView,
  SessionDetailView,
  TranscriptPage,
} from "./types";

export class ApiProblem extends Error {
  readonly problem: Problem;
  readonly status: number;
  constructor(status: number, problem: Problem) {
    super(problem.detail);
    this.status = status;
    this.problem = problem;
  }
}

/** A parsed error body is the server's envelope only when `code` and `detail` are both strings;
 * anything else (FastAPI's default `{"detail": [...]}`, a proxy page) must never reach the UI as
 * `undefined` or `[object Object]`. */
function isProblem(body: unknown): body is Problem {
  if (typeof body !== "object" || body === null) return false;
  const { code, detail } = body as { code?: unknown; detail?: unknown };
  return typeof code === "string" && typeof detail === "string";
}

async function problemOf(response: Response): Promise<Problem> {
  const synthesized: Problem = {
    code: `http_${response.status}`,
    detail: response.statusText || `The server refused the request (HTTP ${response.status}).`,
    revision: null,
    current_object_key: null,
  };
  try {
    const body: unknown = await response.json();
    return isProblem(body) ? body : synthesized;
  } catch {
    return synthesized;                                  // the body was not JSON
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: { "content-type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!response.ok) throw new ApiProblem(response.status, await problemOf(response));
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const getFleet = () => request<FleetSnapshot>("/api/fleet");
export const getSession = (key: string) =>
  request<SessionDetailView>(`/api/sessions/${encodeURIComponent(key)}`);
export const getOperation = (id: string) =>
  request<OperationReceipt>(`/api/operations/${encodeURIComponent(id)}`);
/** Paged transcript. The client names a session handle and an opaque server-issued cursor
 * handle only — never a path, offset or pane. */
export const getTranscript = (key: string, cursor?: string | null) =>
  request<TranscriptPage>(
    `/api/sessions/${encodeURIComponent(key)}/transcript`
      + (cursor ? `?cursor=${encodeURIComponent(cursor)}` : ""),
  );

export async function getSource(sessionKey: string, sourceKey: string): Promise<string> {
  const response = await fetch(
    `/api/sessions/${encodeURIComponent(sessionKey)}/sources/${encodeURIComponent(sourceKey)}`,
  );
  if (!response.ok) {
    throw new ApiProblem(response.status, await problemOf(response));
  }
  // text/plain, and it is rendered into a <pre> as a text node — never innerHTML.
  return await response.text();
}

/**
 * ONE request_id PER OPERATOR INTENT, generated when the operator commits to the action and
 * REUSED for every retry of that same intent (backend R9).
 *
 * This is the client half of the deduplication contract: a fresh id per fetch attempt would
 * defeat it entirely, and the operator's double click would dispatch twice. `crypto.randomUUID`
 * is available in every browser this tool targets and in jsdom 26; the fallback exists so a
 * unit test in an older environment does not silently produce a colliding constant.
 */
export function newRequestId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  const hex = (n: number) =>
    Array.from({ length: n }, () => Math.floor(Math.random() * 16).toString(16)).join("");
  return `${hex(8)}-${hex(4)}-4${hex(3)}-a${hex(3)}-${hex(12)}`;
}

export interface ActionBody {
  request_id: string;
  revision: number;
  [key: string]: unknown;
}

export const postAction = (sessionKey: string, action: string, body: ActionBody) =>
  request<OperationReceipt>(
    `/api/sessions/${encodeURIComponent(sessionKey)}/actions/${action}`,
    { method: "POST", body: JSON.stringify(body) },
  );

export const postSpawn = (body: ActionBody) =>
  request<OperationReceipt>("/api/spawn", { method: "POST", body: JSON.stringify(body) });

export const postEndPreview = (sessionKey: string) =>
  request<EndPreview>(`/api/sessions/${encodeURIComponent(sessionKey)}/end-preview`, { method: "POST" });

export const postFinishEnd = (endKey: string, body: ActionBody) =>
  request<OperationReceipt>(`/api/ends/${encodeURIComponent(endKey)}/actions/finish`,
    { method: "POST", body: JSON.stringify(body) });

/** cc-clickable-links. Read-only: which of these path candidates exist for this session.
 * The client sends text only; the server resolves relative ones against the session's root. */
export const checkLinks = (sessionKey: string, candidates: string[]) =>
  request<LinkCheckResponse>(`/api/sessions/${encodeURIComponent(sessionKey)}/links/check`,
    { method: "POST", body: JSON.stringify({ candidates }) });

/** cc-clickable-links. Open one link through the backend (`/usr/bin/open`); a mutation like any
 * other action, so it carries a request_id and the displayed revision. */
export const postOpenLink = (sessionKey: string, body: ActionBody & { kind: "url" | "path"; target: string }) =>
  request<OperationReceipt>(`/api/sessions/${encodeURIComponent(sessionKey)}/actions/open-link`,
    { method: "POST", body: JSON.stringify(body) });

/** Save a project (a name + an existing git directory). Refusals arrive as ApiProblem. */
export const createProject = (body: { name: string; directory: string }) =>
  request<ProjectView>("/api/projects", { method: "POST", body: JSON.stringify(body) });

/** Rename and/or re-point a saved project; its id never changes. Refusals arrive as ApiProblem. */
export const updateProject = (id: string, body: { name: string; directory: string }) =>
  request<ProjectView>(`/api/projects/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(body) });

/** Remove the Command Center entry only; folders, worktrees and sessions are untouched. */
export const deleteProject = (id: string) =>
  request<void>(`/api/projects/${encodeURIComponent(id)}`, { method: "DELETE" });

/** Manual project for one live session incarnation (a server-issued session handle). */
export const assignSession = (sessionKey: string, projectId: string) =>
  request<void>(`/api/projects/assignments/${encodeURIComponent(sessionKey)}`,
    { method: "PUT", body: JSON.stringify({ project_id: projectId }) });

/** "Use repo match": drop the manual assignment so membership is recalculated. */
export const clearAssignment = (sessionKey: string) =>
  request<void>(`/api/projects/assignments/${encodeURIComponent(sessionKey)}`, { method: "DELETE" });

/** Folder browser: directory names only. `path` omitted = the server's home folder. */
export const listDirectory = (path?: string | null, hidden = false) => {
  const query = new URLSearchParams();
  if (path) query.set("path", path);
  if (hidden) query.set("hidden", "1");
  const suffix = query.toString();
  return request<DirectoryListing>(`/api/directories${suffix ? `?${suffix}` : ""}`);
};

/** cc-start-session-picker: the chosen project's not-running session worktrees. Read-only; the
 * server answers 200 with an explicit `state` for every condition the dialog renders. */
export const getDormantSessions = (projectId: string) =>
  request<DormantSessions>(`/api/projects/${encodeURIComponent(projectId)}/dormant-sessions`);

export const postRefresh = () =>
  request<{ coalesced: number; next_attempt_in_s: number }>("/api/refresh", { method: "POST" });