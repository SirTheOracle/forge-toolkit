import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiProblem, getFleet, getSource } from "./api";

// cc-start-name-error: a JSON error body reaches the UI only when it is the server's envelope.
const respond = (status: number, body: string, statusText = "") =>
  vi.stubGlobal("fetch", vi.fn(async () => new Response(body, { status, statusText,
    headers: { "content-type": "application/json" } })));

async function refusal(call: () => Promise<unknown>): Promise<ApiProblem> {
  try { await call(); } catch (e) { if (e instanceof ApiProblem) return e; throw e; }
  throw new Error("expected a refusal");
}

afterEach(() => { vi.unstubAllGlobals(); });

describe("api error bodies", () => {
  it("FastAPI's default {detail: [...]} becomes a synthesized http_422 problem", async () => {
    respond(422, JSON.stringify({ detail: [{ type: "value_error", loc: ["body", "name"], msg: "x", input: "a b" }] }),
      "Unprocessable Entity");
    const e = await refusal(getFleet);
    expect(e.status).toBe(422);
    expect(e.problem).toEqual({ code: "http_422", detail: "Unprocessable Entity", revision: null, current_object_key: null });
  });

  it("an empty status text gives a sentence, not a blank", async () => {
    respond(422, JSON.stringify({ code: 7, detail: "x" }));
    expect((await refusal(getFleet)).problem.detail).toBe("The server refused the request (HTTP 422).");
  });

  it("the server's envelope passes through", async () => {
    const envelope = { code: "invalid_request", detail: "Name can use letters.", revision: null, current_object_key: null };
    respond(422, JSON.stringify(envelope));
    const e = await refusal(getFleet);
    expect(e.problem).toEqual(envelope);
    expect(e.message).toBe("Name can use letters.");
  });

  it("a body that is not JSON keeps the synthesized problem", async () => {
    respond(502, "<html>bad gateway</html>", "Bad Gateway");
    expect((await refusal(getFleet)).problem).toMatchObject({ code: "http_502", detail: "Bad Gateway" });
  });

  it("getSource applies the same check", async () => {
    respond(404, JSON.stringify({ detail: { nested: true } }));
    const e = await refusal(() => getSource("s", "k"));
    expect(e.problem).toMatchObject({ code: "http_404", detail: "The server refused the request (HTTP 404)." });
  });
});
