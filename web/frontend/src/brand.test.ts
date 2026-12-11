/// <reference types="node" />
// command-center-logo: the shipped brand assets. Vitest runs with css: false, so the stylesheet,
// index.html and the assets are read from disk (paths relative to web/frontend, resolved from this file, not the cwd).
import { readFileSync, statSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const ROOT = resolve(fileURLToPath(import.meta.url), "../..");
const file = (path: string) => readFileSync(resolve(ROOT, path), "utf8");
const MARKS = ["src/assets/forge-mark-light.svg", "src/assets/forge-mark-dark.svg"];

/** Decode one base64 PNG data URI (whitespace allowed, as browsers allow it) and read its IHDR size. */
function png(text: string): { width: number; height: number; bytes: number } {
  const match = /data:image\/png;base64,([A-Za-z0-9+/=\s]+)"/.exec(text);
  expect(match, "a base64 PNG data URI").not.toBeNull();
  const data = Buffer.from(match![1]!.replace(/\s+/g, ""), "base64");
  expect(data.subarray(0, 8).toString("hex")).toBe("89504e470d0a1a0a");
  expect(data.subarray(12, 16).toString("ascii")).toBe("IHDR");
  return { width: data.readUInt32BE(16), height: data.readUInt32BE(20), bytes: data.length };
}

describe("brand mark assets", () => {
  it("each theme's mark is a 48px PNG (2x of the 24px it is drawn at), wrapped in a 48px SVG and nothing else", () => {
    for (const path of MARKS) {
      const svg = file(path);
      expect(svg, path).toMatch(/^<svg xmlns="http:\/\/www\.w3\.org\/2000\/svg" width="48" height="48" viewBox="0 0 48 48">/);
      // well-formed XML, or the browser draws nothing (a "--" inside a comment is enough to break it)
      const doc = new DOMParser().parseFromString(svg, "image/svg+xml");
      expect(doc.getElementsByTagName("parsererror"), path).toHaveLength(0);
      expect(doc.documentElement.localName, path).toBe("svg");
      expect(svg.match(/<image /g), path).toHaveLength(1);
      expect(svg, path).not.toMatch(/<(path|rect|circle|g|filter|script)\b/);
      expect(png(svg), path).toMatchObject({ width: 48, height: 48 });
    }
  });
  it("ships well under 100 KB of logo assets in total, favicon included", () => {
    const html = file("index.html");
    const total = MARKS.reduce((sum, path) => sum + statSync(resolve(ROOT, path)).size, 0) + png(html).bytes;
    expect(total).toBeLessThan(100 * 1024);
    expect(total).toBeLessThan(25 * 1024);
  });
  it("gives the page a 32px PNG favicon from the same mark", () => {
    const html = file("index.html");
    expect(html).toMatch(/<link rel="icon" type="image\/png" sizes="32x32" href="data:image\/png;base64,/);
    expect(html.match(/rel="icon"/g)).toHaveLength(1);
    expect(png(html)).toMatchObject({ width: 32, height: 32 });
  });
  it("styles the mark at 24px with the light art by default and the dark art in both dark-theme selectors", () => {
    const css = file("src/styles.css");
    expect(css).toMatch(/\.fi-mark \{ flex: none; width: 24px; height: 24px; background: url\("\.\/assets\/forge-mark-light\.svg"\)/);
    expect(css).toContain(':root[data-theme="dark"] .fi-mark { background-image: url("./assets/forge-mark-dark.svg"); }');
    expect(css).toMatch(/@media \(prefers-color-scheme: dark\) \{\s*:root:not\(\[data-theme\]\) \.fi-mark \{ background-image: url\("\.\/assets\/forge-mark-dark\.svg"\); \}/);
    expect(css).toMatch(/\.fi-brand \{ display: inline-flex; align-items: center; gap: 8px;[^}]*white-space: nowrap; \}/);
  });
  it("the dark art's ground is the dark header colour it sits on (no visible box)", () => {
    // the dark art's ground was measured at #0f1118; it is box-free only on this dark --bg (R2)
    expect(file("src/tokens.css")).toMatch(/:root\[data-theme="dark"\] \{\s*--bg: #0f1217;/);
  });
});
