import { readFileSync } from "node:fs";
import path from "node:path";

import { render, screen, waitFor } from "@testing-library/react";
import { expect, it } from "vitest";

import RichInlineMarkdown from "@/components/common/RichInlineMarkdown";
import RichMarkdownRenderer from "@/components/common/RichMarkdownRenderer";
import SimpleMarkdownRenderer from "@/components/common/SimpleMarkdownRenderer";
import { initI18n } from "@/i18n/init";
import { processMarkdownContent } from "@/lib/latex";
import { normalizeMarkdownForDisplay, repairChineseEmphasis } from "@/lib/markdown-display";

initI18n("en");

/** What the renderer parses. */
const shown = (text: string) => processMarkdownContent(normalizeMarkdownForDisplay(repairChineseEmphasis(text, "zh")));

const PAGE = [
  "<!doctype html>", '<div id="root"></div>', '<input type="text" name="a">', "<textarea></textarea>",
  '<button id="go"></button>', "<my-tag>x</my-tag>", "<p></p>", "<table><tr><td></td></tr></table>",
];
const PYTHON = [
  "import os", "", "", "#comment", "def f(**kw):", '    s = "\\u4f60\\u597d\\u554a"', "    return 2**3**2, x[1], '$5 $6'",
  "", "", "[TOC]", "**a: **b", "| a |", "|---|", "|  |",
];
const fenced = (lines: string[], fence = "```", before = "") =>
  [`${fence}code`, ...lines, fence].map((line) => before + line).join("\n");

it.each([
  ["a page", fenced(PAGE)],
  ["a program", fenced(PYTHON)],
  ["tildes", fenced(PAGE, "~~~")],
  ["a fence that shows a fence", fenced(["```html", ...PAGE, "```"], "````")],
  ["a list item", `1. First\n\n${fenced(PAGE, "```", "   ")}\n2. Second`],
  ["a nested list item", `- a\n    - b\n\n${fenced(PAGE, "```", "        ")}`],
  ["a quote", fenced(PAGE, "```", "> ")],
  ["code that is still arriving", `Start:\n\n${["```html", ...PAGE, ...PYTHON].join("\n")}`],
  ["code in a sentence", 'Use `<input>`, `<div id="root"></div>` and ``a ` <b-c>``.'],
])("code reaches the renderer as it was written: %s", (_name, text) => {
  expect(shown(text)).toBe(text);
});

it("shows a tag outside code instead of dropping it", () => {
  expect(shown('Write <input type="text"> here.')).toBe('Write `<input type="text">` here.');
  expect(shown("<select><option>A</option></select>")).toBe("`<select><option>`A`</option></select>`");
  expect(shown("`a`<foo>`b`")).toBe("`a` `<foo>` `b`");
  // What is escaped is text already.
  expect(shown("Vec\\<T> and a\\\\<T>")).toBe("Vec\\<T> and a\\\\`<T>`");
  expect(shown("- <input type=\"checkbox\" checked> done")).toBe('- <input type="checkbox" checked> done');
});

it.each([
  "当 pH<pKa 时以质子化形式为主，pH>pKa 时以去质子化形式为主。",
  "当 pH<pKa 时质子化。\n\n当 pH>pKa 时去质子化。",
  "[S]<Km时接近一级，[S]>Km时接近零级",
  "| 条件 | 状态 |\n|---|---|\n| pH<pKa | 质子化 |\n| pH>pKa | 去质子化 |",
  "$pH<pKa$ 时去质子化少，$pH>pKa$ 时去质子化多",
  "若 $V<V_{max}$，则 $[S]>K_m$",
  "平均能量是 $<E>$",
  "$$\nP(t<T\\le t+h,\\ J=j\\mid T>t)\n$$",
  "见 <https://example.com/a>",
])("does not take the text between a less-than and a greater-than sign for a tag: %s", (text) => {
  expect(shown(text)).toBe(text);
});

it.each([
  "If a<b and c>d hold, stop.",
  "If x<y and z>w hold, stop.",
  "从 $5<T cell>到 $10",
  "- pH<pKa 时质子化，pH>pKa 时去质子化",
  "<table><tr><td>pH<pKa 时质子化，pH>pKa 时去质子化</td></tr></table>",
  "> <div>\n> pH<pKa 时质子化，pH>pKa 时去质子化\n> </div>",
])("shows every word of a comparison: %s", async (content) => {
  const words = (text: string) => text.replace(/<\/?(?:table|tr|td|div)>|^- |^> |[\s$]/gm, "");
  const { container } = render(<RichMarkdownRenderer allowHtml enableMath content={content} />);
  await waitFor(() => expect(words(container.textContent ?? "")).toBe(words(content)));
});

it.each([
  ["block", SimpleMarkdownRenderer],
  ["rich block", RichMarkdownRenderer],
  ["inline", RichInlineMarkdown],
] as const)("shows two ranges as ranges and crosses out only between two tildes: %s", (_name, Renderer) => {
  const { container } = render(<Renderer content="最适温度 37~42 ℃，pH 5~9，~~不是 3~5~~。" />);
  expect(container.textContent?.trim()).toBe("最适温度 37~42 ℃，pH 5~9，不是 3~5。");
  expect([...container.querySelectorAll("del")].map((part) => part.textContent)).toEqual(["不是 3~5"]);
});

it("takes a list of numbers in code for a citation only where references are listed", () => {
  expect(shown("`[1, 2, 3]` is a list.")).toBe("`[1, 2, 3]` is a list.");
  expect(shown("Shown before `[1]`.\n\n## References\n\n1. A")).toContain('[1](#references "citation")');
  expect(shown("Shown before `[web-1]`.")).toContain('[web-1](#references "citation")');
});

it("does not let an answer cover or hide the page", async () => {
  const { container } = render(
    <RichMarkdownRenderer
      allowHtml
      content={'<div class="fixed inset-0 bg-white"><p className="hidden">Text</p><button class="x" onclick="go()">Label</button></div>'}
    />,
  );
  await waitFor(() => expect(container.querySelector("div p")).toBeTruthy());
  expect(container.innerHTML).not.toMatch(/fixed|hidden|onclick/);
  expect(container.textContent).toContain("Text");
  expect(container.textContent).toContain("Label");
});

it.each(["$\\ce{H2O -> H+ + OH-}$", "Water is \\ce{H2O}.", "$$\n\\ce{ATP + H2O ->[ATPase] ADP + P_i}\n$$", "$\\pu{30.5 kJ/mol}$"])(
  "draws the chemical formula in %s",
  async (content) => {
    const { container } = render(<RichMarkdownRenderer content={content} enableMath />);
    await waitFor(() => expect(container.querySelector(".katex")).toBeTruthy(), { timeout: 5000 });
    expect(container.querySelector(".katex-error")).toBeNull();
    expect(container.querySelector(".katex-html")?.textContent).not.toContain("\\");
  },
);

it("shows a formula that is still arriving in the colour of the text, without added marks", async () => {
  const source = "$$\nK_m = \\frac{k_1";
  expect(shown(source)).toBe(source);
  const { container } = render(<RichMarkdownRenderer content={source} enableMath />);
  await waitFor(() => expect(container.querySelector(".katex-error")).toBeTruthy(), { timeout: 5000 });
  expect(container.querySelector<HTMLElement>(".katex-error")?.style.color).toBe("inherit");
});

it("shows a code block that has no line yet as empty", () => {
  const { container } = render(<RichMarkdownRenderer content={"Look:\n\n```py"} />);
  expect(container.textContent).not.toContain("undefined");
});

it("does not stand still on a model that repeats an open formula without end", () => {
  // 9,000 open groups took 9 seconds at every step of the answer.
  const endless = "\\ce{ ".repeat(9_000);
  const start = performance.now();
  expect(shown(endless)).toContain("\\ce{ \\ce{");
  expect(performance.now() - start).toBeLessThan(3_000);
});

it("does not take a folder for a chemical formula", () => {
  expect(shown("The folder D:\\ce\\a.txt is empty.")).toBe("The folder D:\\ce\\a.txt is empty.");
});

it("names a picture on this computer instead of showing a broken image", () => {
  const { container } = render(<RichMarkdownRenderer content="![the chart](out/chart.png)" />);
  expect(container.querySelector("img")).toBeNull();
  expect(screen.getByRole("button", { name: "the chart" })).toBeTruthy();
});

it("moves a raised or lowered sign once", () => {
  // The reset moves it with `top`; together with `vertical-align` the "⁻⁶" of "10⁻⁶" flew off.
  const css = readFileSync(path.resolve(process.cwd(), "app/globals.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  expect(/\.prose sub,\s*\.prose sup\s*\{[^}]*\}/.exec(css)?.[0]).toContain("position: static;");
});
