/// <reference types="node" />
// Vitest runs with css: false (vite.config.ts), so the token sheet is read from disk. Vitest runs
// from web/frontend (the config root), so paths are relative to it.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(resolve(process.cwd(), "src/tokens.css"), "utf8");

// design/handoff.md, "Design tokens"
const LIGHT: Record<string, string> = { bg: "#fbfbfa", panel: "#ffffff", line: "#e6e5e0", text: "#1b1b18",
  muted: "#5d5c55", accent: "#2449b8", accentBg: "#eef2fd", accentLine: "#c9d4f5", warn: "#9a4505",
  warnBg: "#fdf0e3", me: "#1b1b18", meText: "#ffffff", btn: "#2449b8", track: "#dddcd6",
  // D1 (command-center-project-inbox): the approved mock's surfaces, accents, danger and elevation.
  railBg: "#f6f7fa", inboxBg: "#fbfcfd", raisedBg: "#ffffff", purple: "#6e41ae", green: "#147653", pink: "#a32a67",
  danger: "#a42a39", shadowPop: "0 14px 30px #0003", shadowDialog: "0 18px 64px #0005", backdrop: "#090d17a0" };
const DARK: Record<string, string> = { bg: "#0f1217", panel: "#171b22", line: "#2a303a", text: "#e8eaed",
  muted: "#9aa3ae", accent: "#a9c1ff", accentBg: "#1b2440", accentLine: "#34447a", warn: "#f5a524",
  warnBg: "#33240a", me: "#2a3448", meText: "#e8eaed", btn: "#3d63dd", track: "#2a303a",
  railBg: "#12161d", inboxBg: "#151920", raisedBg: "#202630", purple: "#c5a6f7", green: "#82d8b5", pink: "#f0a3c9",
  danger: "#f0a1aa", shadowPop: "0 14px 30px #0003", shadowDialog: "0 18px 64px #0005", backdrop: "#090d17a0" };
const HEX = /#[0-9a-fA-F]{3,8}\b/g;
/** Every colour the table defines, including those inside a compound value such as a shadow. */
const ALLOWED = new Set([...Object.values(LIGHT), ...Object.values(DARK)].flatMap((v) => v.match(HEX) ?? []).map((h) => h.toLowerCase()));

/** The declarations inside the first `{ ... }` that follows `selector`. */
function block(selector: string): Record<string, string> {
  const start = css.indexOf(selector);
  expect(start, selector).toBeGreaterThanOrEqual(0);
  const open = css.indexOf("{", start);
  const body = css.slice(open + 1, css.indexOf("}", open));
  return Object.fromEntries([...body.matchAll(/--([A-Za-z0-9-]+):\s*([^;]+);/g)].map((m) => [m[1]!, m[2]!.trim()]));
}

const colours = (values: Record<string, string>) =>
  Object.fromEntries(Object.entries(values).filter(([name]) => name in LIGHT));

describe("design tokens", () => {
  it("defines every light value", () => {
    expect(colours(block(':root[data-theme="light"]'))).toEqual(LIGHT);
  });
  it("defines every dark value in both dark blocks", () => {
    expect(colours(block(":root:not([data-theme])"))).toEqual(DARK);
    expect(colours(block(':root[data-theme="dark"]'))).toEqual(DARK);
  });
  it("uses no colour outside the table", () => {
    for (const hex of css.match(HEX) ?? []) expect(ALLOWED.has(hex.toLowerCase()), hex).toBe(true);
  });
  it("names only the brief's sizes, radii, tap target and column", () => {
    const scale = block(":root {\n  --fs-12");
    expect(scale).toMatchObject({ "fs-12": "12px", "fs-13": "13px", "fs-14": "14px", "fs-15": "15px", "fs-16": "16px",
      "fs-20": "20px", "r-8": "8px", "r-10": "10px", "r-14": "14px", "r-16": "16px", tap: "44px", col: "800px" });
  });
  it("starts --font-ui with the family the bundled Inter package declares", () => {
    const fontCss = readFileSync(resolve(process.cwd(), "node_modules/@fontsource-variable/inter/index.css"), "utf8");
    const declared = /font-family:\s*['"]([^'"]+)['"]/.exec(fontCss)?.[1];
    const first = /--font-ui:\s*"([^"]+)"/.exec(css)?.[1];
    expect(declared).toBeTruthy();
    expect(first).toBe(declared);
  });
  it("is the only source of colour for the stylesheet, which uses no legacy variable names", () => {
    const styles = readFileSync(resolve(process.cwd(), "src/styles.css"), "utf8");
    for (const hex of styles.match(HEX) ?? []) expect(ALLOWED.has(hex.toLowerCase()), hex).toBe(true);
    for (const legacy of ["--rail", "--raised", "--well", "--ember", "--glow", "--quench", "--steel", "--owner", "--link",
      "--hot", "--ok", "--ui", "--prose", "--mono"]) {
      expect(styles.includes(`var(${legacy})`), legacy).toBe(false);
    }
  });
});
