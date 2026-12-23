import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import RichInlineMarkdown from "@/components/common/RichInlineMarkdown";
import RichMarkdownRenderer from "@/components/common/RichMarkdownRenderer";
import SimpleMarkdownRenderer from "@/components/common/SimpleMarkdownRenderer";
import { initI18n } from "@/i18n/init";

initI18n("zh");

// A marker between a full-width mark and a character: models write it all the time.
const LINES = [
  ["**先读这一段：**细胞呼吸分三步", "先读这一段："],
  ["关键是**“氧化磷酸化”**这一步", "“氧化磷酸化”"],
  ["这叫**底物水平磷酸化（SLP）**，不需要氧气", "底物水平磷酸化（SLP）"],
] as const;

describe.each([
  ["block", SimpleMarkdownRenderer],
  ["rich block", RichMarkdownRenderer],
  ["inline", RichInlineMarkdown],
] as const)("Chinese emphasis in the %s renderer", (_name, Renderer) => {
  it.each(LINES)("%s", (content, bold) => {
    const { container } = render(<Renderer content={content} />);
    expect(screen.getByText(bold).tagName).toBe("STRONG");
    expect(container.textContent).not.toContain("**");
  });
});

it.each([
  ["block", SimpleMarkdownRenderer],
  ["rich block", RichMarkdownRenderer],
] as const)("a quote in the %s renderer stands upright, as Chinese has no italics", (_name, Renderer) => {
  const { container } = render(<Renderer content={"> **更正**：应为 35 个 ATP。"} />);
  const quote = container.querySelector("blockquote");
  expect(quote?.textContent).toContain("更正：应为 35 个 ATP。");
  expect(quote?.outerHTML).not.toContain("italic");
});
