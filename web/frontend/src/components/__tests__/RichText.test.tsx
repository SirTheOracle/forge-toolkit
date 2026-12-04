import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import RichText from "../RichText";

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
