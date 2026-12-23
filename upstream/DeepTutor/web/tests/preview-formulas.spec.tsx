import { render, waitFor } from "@testing-library/react";
import { expect, it } from "vitest";

import RichMarkdownRenderer from "@/components/common/RichMarkdownRenderer";
import { initI18n } from "@/i18n/init";
import { normalizeMathMarkup } from "@/lib/latex-normalize";

initI18n("en");

/** A formula as models write it, and what the preview reads in its place. */
const SHAPES: Array<[string, string, string]> = [
  ["in a sentence", "此时 \\(V_{\\max}\\) 不变，\\(K_m\\) 增大。", "此时 $V_{\\max}$ 不变，$K_m$ 增大。"],
  ["on lines of its own", "\\[\nV = \\frac{a}{b}\n\\]", "$$\nV = \\frac{a}{b}\n$$"],
  ["in a list item", "1. 速率：\n   \\[\n   V = \\frac{a}{b}\n   \\]", "1. 速率：\n   $$\n   V = \\frac{a}{b}\n   $$"],
  ["on one line", "\\[ V = \\frac{a}{b} \\]", "$$V = \\frac{a}{b}$$"],
  ["over two lines", "\\[ V = a\n+ b \\] 即总速率", "$$V = a + b$$\n 即总速率"],
  ["behind a word", "其中 \\[\nV = a\n\\]", "其中 $$V = a$$\n\n"],
  ["without delimiters", "\\begin{aligned}\na &= b \\\\\nc &= d\n\\end{aligned}", "$$\\begin{aligned} a &= b \\\\ c &= d \\end{aligned}$$\n\n\n"],
  ["in doubled delimiters", "$$\n\\( V = a \\)\n$$", "$$\nV = a\n$$"],
];

it.each(SHAPES)("a formula %s stays on its lines", (_name, written, read) => {
  expect(normalizeMathMarkup(`前文\n${written}\n后文`, { keepLines: true })).toBe(`前文\n${read}\n后文`);
});

it("the preview draws the formulas and still knows the line of every paragraph", async () => {
  const draft = ["此时 \\(V_{\\max}\\) 不变。", "", "\\[", "V = \\frac{a}{b}", "\\]", "", "花了 $5 和 $10。", "", "最后一段"];
  const { container } = render(<RichMarkdownRenderer content={draft.join("\n")} enableMath trackSourceLines />);
  await waitFor(() => expect(container.querySelectorAll(".katex")).toHaveLength(2));
  expect(container.querySelectorAll(".katex-display")).toHaveLength(1);
  expect(container.querySelector(".katex-error")).toBeNull();
  const lines = [...container.querySelectorAll("p[data-source-line]")].map((p) => [
    Number(p.getAttribute("data-source-line")),
    p.textContent,
  ]);
  expect(lines.slice(-2)).toEqual([[7, "花了 $5 和 $10。"], [9, "最后一段"]]);
});
