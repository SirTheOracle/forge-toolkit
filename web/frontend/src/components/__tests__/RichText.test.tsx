import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import RichText from "../RichText";
import type { LinkTarget, RichLinks } from "../../links";
import type { PathKind } from "../../types";

describe("RichText", () => {
  it("formats bold, code and bullets without showing the Markdown markers", () => {
    const { container } = render(<RichText text={"Done.\n\n- **Merged:** PR is in (`abc123`)\n- second item"} />);
    expect(screen.getByText("Merged:").tagName).toBe("STRONG");
    expect(screen.getByText("abc123").tagName).toBe("CODE");
    expect(container.querySelectorAll("li")).toHaveLength(2);
    expect(container.textContent).not.toContain("**");
    expect(container.textContent).not.toContain("`");
  });

  it("keeps HTML in a message as literal text", () => {
    const { container } = render(<RichText text={"<script>alert(1)</script> and <b>bold</b>"} />);
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("b")).toBeNull();
    expect(screen.getByText("<script>alert(1)</script> and <b>bold</b>")).toBeInTheDocument();
  });

  it("keeps fenced code and tables as written", () => {
    const { container } = render(<RichText text={"```\nforge **status**\n```\n| a | b |\n| - | - |"} />);
    const blocks = container.querySelectorAll("pre");
    expect(blocks).toHaveLength(2);
    expect(blocks[0]!.textContent).toBe("forge **status**");
  });
});

// cc-clickable-links ─────────────────────────────────────────────────────────

/** A sample with URLs and paths in every block kind. */
const SAMPLE = "# Links at /tmp and ~/x\n\nSee https://example.com/a?b=1. and (https://x.test/p) then `web/backend/app.py:12` or **/etc/hosts**.\n\n- item web/frontend/src and and/or\n1. step `https://y.test`\n\n```\n/usr/bin https://z.test\n```\n| a/b | https://t.test |\n| - | - |";
/** RichText's output for SAMPLE captured from the pre-change component (main @ 7ba6fe4). */
const SAMPLE_BEFORE = '<div class="rich"><p class="rich-heading">Links at /tmp and ~/x</p><p>See https://example.com/a?b=1. and (https://x.test/p) then <code>web/backend/app.py:12</code> or <strong>/etc/hosts</strong>.</p><ul><li>item web/frontend/src and and/or</li></ul><ol><li>step <code>https://y.test</code></li></ol><pre class="rich-code">/usr/bin https://z.test</pre><pre class="rich-code">| a/b | https://t.test |\n| - | - |</pre></div>';

function fakeLinks(kinds: Record<string, PathKind | null>, refusal: string | null = null) {
  const cache = new Map<string, PathKind | null>();
  const resolve = vi.fn(async (names: string[]) => { for (const n of names) cache.set(n, kinds[n] ?? null); });
  const open = vi.fn(async (_target: LinkTarget, _onSlow?: () => void) => refusal);
  const links: RichLinks = { known: (c) => cache.get(c), resolve, open };
  return { links, resolve, open };
}

describe("RichText links", () => {
  it("renders byte-identically to before when no links context is passed (C4)", () => {
    const { container } = render(<RichText text={SAMPLE} />);
    expect(container.innerHTML).toBe(SAMPLE_BEFORE);
    expect(container.querySelector("button")).toBeNull();
  });

  it("with a context, unconfirmed paths and no URLs leave the output unchanged (C3)", async () => {
    const text = "# Paths at /tmp and ~/x\n\nSee `web/backend/app.py:12` or **/etc/hosts** and and/or.\n\n- item web/frontend/src";
    const before = render(<RichText text={text} />);
    const html = before.container.innerHTML;
    before.unmount();
    const { links, resolve } = fakeLinks({});
    const { container } = render(<RichText text={text} links={links} />);
    await waitFor(() => expect(resolve).toHaveBeenCalled());
    expect(container.innerHTML).toBe(html);
  });

  it("links a URL in prose with trailing punctuation outside it", () => {
    const { links } = fakeLinks({});
    const { container } = render(<RichText text={"See https://example.com/a?b=1. Then (https://x.test/p)."} links={links} />);
    const first = screen.getByRole("button", { name: "Open https://example.com/a?b=1 in browser" });
    expect(first.textContent).toBe("https://example.com/a?b=1");
    expect(screen.getByRole("button", { name: "Open https://x.test/p in browser" }).textContent).toBe("https://x.test/p");
    expect(container.textContent).toBe("See https://example.com/a?b=1. Then (https://x.test/p).");
  });

  it("links a confirmed path only after the backend confirms it; and/or stays text", async () => {
    const { links, resolve } = fakeLinks({ "/Users/me/proj": "directory", "web/backend/app.py:12": "file" });
    const { container } = render(<RichText text={"Folder /Users/me/proj, file web/backend/app.py:12, gone web/nope.py and and/or."} links={links} />);
    expect(container.querySelector("button")).toBeNull();                     // nothing before the answer
    expect(await screen.findByRole("button", { name: "Open folder /Users/me/proj in Finder" })).toHaveTextContent("/Users/me/proj");
    expect(screen.getByRole("button", { name: "Show web/backend/app.py:12 in Finder" })).toHaveTextContent("web/backend/app.py:12");
    expect(container.querySelectorAll("button")).toHaveLength(2);
    expect(resolve).toHaveBeenCalledWith(["/Users/me/proj", "web/backend/app.py:12", "web/nope.py", "and/or"]);
    expect(container.textContent).toBe("Folder /Users/me/proj, file web/backend/app.py:12, gone web/nope.py and and/or.");
  });

  it("links an inline code path and keeps its code styling", async () => {
    const { links } = fakeLinks({ "web/backend/app.py": "file" });
    render(<RichText text={"Edited `web/backend/app.py` and `not a path`."} links={links} />);
    const link = await screen.findByRole("button", { name: "Show web/backend/app.py in Finder" });
    expect(link.querySelector("code")?.textContent).toBe("web/backend/app.py");
    expect(screen.getByText("not a path").tagName).toBe("CODE");
  });

  it("links in headings, list items and bold text", async () => {
    const { links } = fakeLinks({ "/tmp": "directory", "web/frontend/src": "directory", "/etc/hosts": "file" });
    const { container } = render(<RichText text={"# Under /tmp\n\n- see web/frontend/src\n\n**/etc/hosts** https://x.test"} links={links} />);
    await screen.findByRole("button", { name: "Open folder /tmp in Finder" });
    expect(container.querySelector(".rich-heading button")).not.toBeNull();
    expect(container.querySelector("li button")?.textContent).toBe("web/frontend/src");
    expect(container.querySelector("strong button")?.textContent).toBe("/etc/hosts");
    expect(screen.getByRole("button", { name: "Open https://x.test in browser" })).toBeInTheDocument();
  });

  it("leaves fenced code and tables untouched and never asks about them", async () => {
    const { links, resolve } = fakeLinks({ "/usr/bin": "directory", "a/b": "file" });
    const { container } = render(<RichText text={"```\n/usr/bin https://z.test\n```\n| a/b | https://t.test |\n| - | - |"} links={links} />);
    await new Promise((r) => setTimeout(r, 20));
    expect(container.querySelector("button")).toBeNull();
    expect(resolve).not.toHaveBeenCalled();
    expect(container.querySelectorAll("pre")[0]!.textContent).toBe("/usr/bin https://z.test");
  });

  it("clicking calls the opener with the kind and the displayed string", async () => {
    const { links, open } = fakeLinks({ "web/backend/app.py:12": "file" });
    render(<RichText text={"https://example.com/a and web/backend/app.py:12"} links={links} />);
    fireEvent.click(screen.getByRole("button", { name: "Open https://example.com/a in browser" }));
    fireEvent.click(await screen.findByRole("button", { name: "Show web/backend/app.py:12 in Finder" }));
    await waitFor(() => expect(open).toHaveBeenCalledTimes(2));
    expect(open.mock.calls.map((call) => call[0])).toEqual([{ kind: "url", text: "https://example.com/a" },
      { kind: "path", text: "web/backend/app.py:12" }]);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("labels a package the backend reports as a file 'Show … in Finder', never 'Open folder'", async () => {
    const { links } = fakeLinks({ "web/Tool.app": "file", "web/docs": "directory" });
    render(<RichText text={"Built web/Tool.app from web/docs"} links={links} />);
    expect(await screen.findByRole("button", { name: "Show web/Tool.app in Finder" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open folder web/docs in Finder" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Open folder web\/Tool\.app/ })).toBeNull();
  });

  it("ignores clicks until the open has a final answer, and says 'Still opening…' when slow", async () => {
    let finish: (value: string | null) => void = () => undefined;
    const open = vi.fn((_target: LinkTarget, onSlow?: () => void) => new Promise<string | null>((done) => {
      onSlow?.(); finish = done;
    }));
    const links: RichLinks = { known: () => undefined, resolve: async () => undefined, open };
    render(<RichText text={"https://example.com"} links={links} />);
    const link = screen.getByRole("button", { name: "Open https://example.com in browser" });
    fireEvent.click(link);
    fireEvent.click(link);
    expect(open).toHaveBeenCalledTimes(1);
    expect(link).toHaveAttribute("aria-busy", "true");
    expect(await screen.findByRole("status")).toHaveTextContent("Still opening…");
    await act(async () => { finish(null); });
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.click(link);
    expect(open).toHaveBeenCalledTimes(2);
  });

  it("shows a refusal inline next to the link", async () => {
    const { links } = fakeLinks({}, "No file or folder named web/x.py exists for this session.");
    render(<RichText text={"https://example.com"} links={links} />);
    const link = screen.getByRole("button", { name: "Open https://example.com in browser" });
    expect(link).toHaveAttribute("type", "button");
    link.focus();
    expect(document.activeElement).toBe(link);
    fireEvent.click(link);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("No file or folder named web/x.py exists for this session.");
    expect(link.nextElementSibling).toBe(alert);
  });

  it("never asks again for the same text on a re-render, and never emits HTML", async () => {
    const { links, resolve } = fakeLinks({ "web/x.py": "file" });
    const text = "<b>x</b> web/x.py https://e.test/<script>";
    const ui = render(<RichText text={text} links={links} />);
    await screen.findByRole("button", { name: "Show web/x.py in Finder" });
    ui.rerender(<RichText text={text} links={links} />);
    ui.rerender(<RichText text={text} links={links} />);
    await new Promise((r) => setTimeout(r, 20));
    expect(resolve).toHaveBeenCalledTimes(1);
    expect(ui.container.querySelector("script")).toBeNull();
    expect(ui.container.querySelector("b")).toBeNull();
    expect(ui.container.textContent).toBe(text);
  });
});

describe("message tables", () => {
  const sample = [
    "| Setting | Value | ActiveCampaign name |",
    "|---|---|---|",
    "| Automation | 31 | GoParentai Prep Pass |",
    "| Paid tag | 27 | GPA – Prep Pass Active |",
    "| Pass-end field | 9 | Prep Pass end date (a Date field) |",
    "| Reminder field | 8 | Prep Pass reminder |",
    "| Title field | 7 | Workshop title |",
    "| Adopt legacy-automation buyers | Off | |",
    "| Prep Pass active | On | |",
  ].join("\n");

  it("renders the full Prep Pass example between prose and a question", () => {
    const { container } = render(<RichText text={"Settings\n" + sample + "\nWhat should I change?"} />);
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Message table" })).toHaveAttribute("tabindex", "0");
    expect(container.querySelectorAll('thead th[scope="col"]')).toHaveLength(3);
    expect(container.querySelectorAll("tbody tr")).toHaveLength(7);
    expect(screen.getAllByRole("cell")).toHaveLength(21);
    expect(screen.getByRole("cell", { name: "On" })).toBeInTheDocument();
    expect(container.querySelectorAll("tbody td:empty")).toHaveLength(2);
    expect(screen.getByText("What should I change?").tagName).toBe("P");
    expect(container.querySelector("pre")).toBeNull();
  });

  it("supports optional outer pipes, CRLF, short dividers and column alignment", () => {
    render(<RichText text={"Item | Unit | Qty\r\n:- | :-: | -:\r\nA | hours | 22"} />);
    expect(screen.getByRole("columnheader", { name: "Item" })).toHaveStyle({ textAlign: "left" });
    expect(screen.getByRole("cell", { name: "hours" })).toHaveStyle({ textAlign: "center" });
    expect(screen.getByRole("cell", { name: "22" })).toHaveStyle({ textAlign: "right" });
  });

  it("keeps escaped pipes and code pipes in a single cell and supports bold", () => {
    const { container } = render(<RichText text={"A|B|C\n---|---|---\nx\\|y|`foo|bar`|**Done**"} />);
    expect(screen.getByRole("cell", { name: "x|y" })).toBeInTheDocument();
    expect(container.querySelector("td code")).toHaveTextContent("foo|bar");
    expect(container.querySelector("td strong")).toHaveTextContent("Done");
  });

  it("never runs HTML or resolves links in table cells", () => {
    const { links, resolve, open } = fakeLinks({});
    const { container } = render(<RichText text={"|a|b|\n|---|---|\n|<img src=x>|https://t.test|\n|/tmp/app.ts|`../a.js`|"} links={links} />);
    expect(screen.getByText("<img src=x>")).toBeInTheDocument();
    expect(container.querySelector("img, button, a")).toBeNull();
    expect(resolve).not.toHaveBeenCalled();
    expect(open).not.toHaveBeenCalled();
  });

  it("keeps a fenced table literal and separates adjacent tables from lists", () => {
    const { container } = render(<RichText text={"```md\n" + sample + "\n```\n- next\n" + sample + "\n" + sample + "\n1. Done"} />);
    expect(container.querySelector("pre")?.textContent).toBe(sample);
    expect(screen.getAllByRole("table")).toHaveLength(2);
    expect(container.querySelectorAll("li")).toHaveLength(2);
  });

  it.each([
    "| a | b |\n|---|---|",
    "| a | b |\n|---|---|\n|one|",
    "| a | b |\n|---|---|\n|one|two|three|",
    "| a | b |\n|---|---|---|\n|one|two|",
    "| a | b |\n| === | --- |\n|one|two|",
  ])("preserves incomplete or ragged source verbatim for %s", (text) => {
    const { container } = render(<RichText text={text} />);
    expect(screen.queryByRole("table")).toBeNull();
    expect(container.querySelector("pre")?.textContent).toBe(text);
  });

  it("keeps headings, lists and standalone commands outside the table", () => {
    const command = "printf name | sort";
    const text = [
      "A|B", "-|-", "C|D", "# More | information", "- List | with a pipe", "", command,
    ].join("\n");
    render(<RichText text={text} />);
    expect(screen.getAllByRole("cell")).toHaveLength(2);
    expect(screen.getByText("More | information")).toHaveClass("rich-heading");
    expect(screen.getByRole("listitem")).toHaveTextContent("List | with a pipe");
    expect(screen.getByText(command).tagName).toBe("P");
  });

  it("keeps a bare ragged block literal", () => {
    const text = "A | B\n- | -\nC | D | E";
    const { container } = render(<RichText text={text} />);
    expect(screen.queryByRole("table")).toBeNull();
    expect(container.querySelector("pre")?.textContent).toBe(text);
  });

  it("leaves ordinary prose with a pipe alone", () => {
    render(<RichText text="Use A | B as a label." />);
    expect(screen.getByText("Use A | B as a label.").tagName).toBe("P");
  });
});
