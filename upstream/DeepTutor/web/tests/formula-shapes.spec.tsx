import { readFileSync } from "node:fs";
import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import RichMarkdownRenderer from "@/components/common/RichMarkdownRenderer";
import { initI18n } from "@/i18n/init";
import { processMarkdownContent } from "@/lib/latex";
import { normalizeMathMarkup } from "@/lib/latex-normalize";

initI18n("en");
afterEach(cleanup);

/**
 * What is drawn, one line for a paragraph or list item: `‹…›` is a formula in
 * the line, `«…»` one on lines of its own, `*…*` bold text.
 */
async function drawn(content: string, preview = false): Promise<string[]> {
  const { container } = render(<RichMarkdownRenderer content={content} enableMath trackSourceLines={preview} />);
  await waitFor(() => expect(container.querySelector(".katex")).toBeTruthy(), { timeout: 5000 });
  expect(container.querySelector(".katex-error")).toBeNull();
  const page = container.cloneNode(true) as HTMLElement;
  for (const formula of page.querySelectorAll(".katex")) {
    const latex = formula.querySelector("annotation")?.textContent?.replace(/\s+/g, " ").trim();
    formula.textContent = formula.closest(".katex-display") ? `\n«${latex}»\n` : `‹${latex}›`;
  }
  for (const bold of page.querySelectorAll("strong")) bold.textContent = `*${bold.textContent}*`;
  for (const item of page.querySelectorAll("li")) item.prepend("• ");
  for (const block of page.querySelectorAll("p, li, blockquote, td, th, ol, ul")) block.append("\n");
  return (page.textContent ?? "").split("\n").map((line) => line.trim()).filter(Boolean);
}

/** A display formula as models write it, and what the reader sees of the answer. */
const DISPLAY: Array<[name: string, written: string, seen: string[]]> = [
  ["with text behind its last fence", "速率：\n$$\nV = a\n$$ 即总速率。\n\n后文 **重点**", ["速率：", "«V = a»", "即总速率。", "后文 *重点*"]],
  ["with both fences on its lines", "速率：\n$$V = a\n+ b$$\n\n后文 **重点**", ["速率：", "«V = a + b»", "后文 *重点*"]],
  ["that begins in a sentence", "所以 $$V = a\n+ b$$\n\n后文 **重点**", ["所以", "«V = a + b»", "后文 *重点*"]],
  ["that nothing closes", "速率：\n$$\nV = a\n\n后文 **重点**，其中 $x$ 是", ["速率：", "«V = a»", "后文 *重点*，其中 ‹x› 是"]],
  ["with a blank line in it", "$$\nV = a\n\n+ b\n$$\n\n后文 **重点**", ["«V = a + b»", "后文 *重点*"]],
  ["in doubled delimiters", "$$\n\\[ V = a \\]\n$$\n\n后文 **重点**", ["«V = a»", "后文 *重点*"]],
  ["between single dollar signs", "$\nV = \\frac{a}{b}\n$\n\n后文 **重点**", ["«V = \\frac{a}{b}»", "后文 *重点*"]],
  ["in a numbered step", "1. 速率：\n   \\[\n   V = a\n   \\]\n   其中\n2. 下一步 **重点**", ["• 速率：", "«V = a»", "其中", "• 下一步 *重点*"]],
  ["in a numbered step, not indented", "1. 速率：\n   $$\nV = a\n   $$\n   其中\n2. 下一步 **重点**", ["• 速率：", "«V = a»", "其中", "• 下一步 *重点*"]],
  ["in a quote", "> 应为\n> \\[\n> V = a\n> + b\n> \\]\n> 因此 **重点**", ["应为", "«V = a + b»", "因此 *重点*"]],
  ["in a numbered step of a quote", "> 1. 速率：\n>    \\[\n>    V = a\n>    \\]\n>    其中\n> 2. 下一步", ["• 速率：", "«V = a»", "其中", "• 下一步"]],
];

describe("a display formula", () => {
  it.each(DISPLAY)("%s is drawn, and so is the rest of the answer", async (_name, written, seen) => {
    expect(await drawn(written)).toEqual(seen);
    // The preview follows the editor line by line, so a formula without room for its fences stays in its line.
    const flat = (lines: string[]) => lines.join("").replace(/[«»‹›\s]/g, "");
    expect(flat(await drawn(written, true))).toBe(flat(seen));
    expect(normalizeMathMarkup(written, { keepLines: true }).split("\n")).toHaveLength(written.split("\n").length);
  });

  it("does not end the list or the quote it stands in", async () => {
    const written = "1. 甲\n   \\[\n   V = a\n   \\]\n2. 乙\n\n> 丙\n> \\[\n> V = b\n> \\]\n> 丁";
    const { container } = render(<RichMarkdownRenderer content={written} enableMath />);
    await waitFor(() => expect(container.querySelectorAll(".katex-display")).toHaveLength(2), { timeout: 5000 });
    expect(container.querySelectorAll("ol")).toHaveLength(1);
    expect(container.querySelectorAll("li")).toHaveLength(2);
    expect(container.querySelectorAll("blockquote")).toHaveLength(1);
  });

  it("stays in the cell of its table and in its bold text", async () => {
    const { container } = render(
      <RichMarkdownRenderer content={"| 量 | 式 |\n|---|---|\n| 甲 | \\[P(A|B) = 1\\] |\n\n**\\[V = a\\]**"} enableMath />,
    );
    await waitFor(() => expect(container.querySelectorAll(".katex")).toHaveLength(2), { timeout: 5000 });
    expect(container.querySelectorAll("td")).toHaveLength(2);
    expect(container.querySelector("td:last-child .katex")).toBeTruthy();
    expect(container.querySelector("strong .katex")).toBeTruthy();
  });

  it("may be as long as a whole derivation", async () => {
    const steps = Array.from({ length: 12 }, (_, i) => `v_{${i}} &= \\frac{V_{\\max}[S]_{${i}}}{K_m + [S]_{${i}}} = ${i * 3}`);
    const aligned = `\\begin{aligned}\n${steps.join(" \\\\\n")}\n\\end{aligned}`;
    const seen = ["推导：", `«${aligned.replace(/\s+/g, " ")}»`, "所以成立。"];
    expect(await drawn(`推导：\n\\[\n${aligned}\n\\]\n所以成立。`)).toEqual(seen);
    const line = steps.join(",\\ ").replaceAll("&", "");
    expect(await drawn(`推导：\\(${line}\\) 成立。`)).toEqual([`推导：‹${line.replace(/\s+/g, " ")}› 成立。`]);
  });

  it("is scrolled where it is wider than the answer", () => {
    const css = readFileSync("app/globals.css", "utf8");
    expect(css).toMatch(/\nspan\.katex-display \{[^}]*overflow: auto hidden;/);
  });
});

describe("a formula in a sentence", () => {
  it("may be the short name of a molecule or a list of numbers", async () => {
    expect(await drawn("形成 $ESI$、$[ESI]$ 和 $NADH$，$cAMP$ 增加，$NAD+$ 减少，速度为 $25、40、57$，范围 $0.25–1.65$。")).toEqual([
      "形成 ‹ESI›、‹[ESI]› 和 ‹NADH›，‹cAMP› 增加，‹NAD+› 减少，速度为 ‹25、40、57›，范围 ‹0.25–1.65›。",
    ]);
  });

  it("is not taken from prices, shell variables or brackets around words", async () => {
    const plain = "每份 $5/$10，从 $5 涨到 $10，用 $HOME/$USER，\\(底物浓度\\)";
    expect(await drawn(`${plain}，$x$`)).toEqual([`${plain.replaceAll("\\", "")}，‹x›`]);
  });

  it("keeps the signs that KaTeX refuses in units and words", async () => {
    const written = "$30.5\\ \\text{kJ·mol}^{-1}$，$\\text{a≠b}$，$\\text{x∉A}$，$\\text{∑、∏、∫}$，$a·b$";
    const { container } = render(<RichMarkdownRenderer content={written} enableMath />);
    await waitFor(() => expect(container.querySelectorAll(".katex")).toHaveLength(5), { timeout: 5000 });
    const text = [...container.querySelectorAll(".katex-html")].map((formula) => formula.textContent);
    expect(text[0]).toContain("kJ⋅mol");
    expect(text[3]).toContain("∑、∏、∫");
    expect(text.join("")).not.toContain("\\");
  });

  it("keeps what follows a percent sign", async () => {
    const { container } = render(<RichMarkdownRenderer content={"$x = 10% + y$ 与 $50\\%$\n\n$$\nz = 5% \\\\\nw = 6\n$$"} enableMath />);
    await waitFor(() => expect(container.querySelectorAll(".katex")).toHaveLength(3), { timeout: 5000 });
    const text = [...container.querySelectorAll(".katex-html")].map((formula) => formula.textContent?.replace(/\u200b/g, ""));
    expect(text).toEqual(["x=10%+y", "50%", "z=5%w=6"]);
  });
});

it("a formula breaks only between its terms, so the marks beside it stay on its line", async () => {
  const written = "实际数值（**$RT\\ln Q \\approx -18.8 + 0.3$**），不是「$V$」。\n\n$$a = b + c$$";
  const { container } = render(<RichMarkdownRenderer content={written} enableMath />);
  await waitFor(() => expect(container.querySelectorAll(".katex")).toHaveLength(3), { timeout: 5000 });

  const [long, short, wide] = container.querySelectorAll(".katex");
  const terms = long.querySelectorAll(".katex-html > .base").length;
  expect(terms).toBeGreaterThan(1);
  expect(long.querySelectorAll(".katex-html > wbr")).toHaveLength(terms - 1);
  expect(long.className).toContain("whitespace-nowrap");

  // The bracket before it is held as well, also from outside of the bold text.
  for (const [mark, before] of [["（", long.closest("strong")], ["「", short]] as const) {
    const held = before?.previousElementSibling;
    expect(held?.textContent).toBe(mark);
    expect(held?.className).toBe("whitespace-nowrap");
  }
  expect(container.querySelector("p")?.textContent).toContain("实际数值（");
  // A formula on a line of its own is scrolled and never broken.
  expect(wide.querySelector("wbr")).toBeNull();
});

it("a formula that was put in its place is not moved again", () => {
  for (const [, written] of DISPLAY) {
    const once = processMarkdownContent(written);
    expect(processMarkdownContent(once)).toBe(once);
    const kept = normalizeMathMarkup(written, { keepLines: true });
    expect(normalizeMathMarkup(kept, { keepLines: true })).toBe(kept);
  }
});

it("does not stand still on a model that repeats a formula in a list without end", () => {
  const endless = `1. 甲\n${"   \\[\n   V = a\n   \\]\n".repeat(5_000)}`;
  const start = performance.now();
  expect(processMarkdownContent(endless)).toContain("   $$\n   V = a\n   $$");
  expect(performance.now() - start).toBeLessThan(3_000);
});
