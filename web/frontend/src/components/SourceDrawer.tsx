import { useRef, useState } from "react";
import { getSource } from "../api";
import type { SourceStatus } from "../types";

interface Props {
  sessionKey: string;
  sources: SourceStatus[];
}

export default function SourceDrawer({ sessionKey, sources }: Props) {
  type Reading =
    | { key: string; state: "loading" }
    | { key: string; state: "ready"; body: string }
    | { key: string; state: "error"; error: string };
  const [reading, setReading] = useState<Reading | null>(null);
  const generation = useRef(0);
  async function show(key: string) {
    const request = ++generation.current;
    if (reading?.key === key) {
      setReading(null);
      return;
    }
    setReading({ key, state: "loading" });
    try {
      const body = await getSource(sessionKey, key);
      if (request === generation.current) setReading({ key, state: "ready", body });
    } catch (exc) {
      if (request === generation.current) setReading({ key, state: "error", error: String(exc) });
    }
  }

  return (
    <div className="card">
      <h3>Sources</h3>
      <dl className="fact">
        {sources.map((source) => (
          <div key={source.key} style={{ display: "contents" }}>
            <dt>
              <button className="link" aria-expanded={reading?.key === source.key} onClick={() => void show(source.key)}>
                {source.label}
              </button>
            </dt>
            <dd className={source.state === "ok" ? "" : "stale"}>
              {source.state}
              {source.detail ? ` — ${source.detail}` : ""}
              <span className="provenance">
                {" "}
                · observed {source.observed_at ?? "never"}
                {source.source_at ? ` · source stamp ${source.source_at}` : ""}
                {source.read_limit_hit ? " · read limit hit" : ""}
              </span>
            </dd>
          </div>
        ))}
      </dl>
      {reading?.state === "loading" && <p role="status">Loading source…</p>}
      {reading?.state === "error" && <p className="bad" role="alert">{reading.error}</p>}
      {/* React renders a string child as a TEXT NODE. Markdown and YAML from .dev/ are shown
          escaped by construction — there is no dangerouslySetInnerHTML anywhere in this app. */}
      {reading?.state === "ready" && <pre>{reading.body}</pre>}
    </div>
  );
}