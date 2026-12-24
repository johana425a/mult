import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { TextUnitView } from "@/components/reading/TextUnitView";
import { initI18n } from "@/i18n/init";
import { getMaterialMedia, getUnitText, type AnnotationItem } from "@/lib/reading-api";
import { textFromDomSelection } from "@/lib/selection-tutor";

initI18n("en");

const drawn = vi.hoisted(() => ({ rows: [] as Array<{ target: { selector: Array<{ start: number; end: number }> } }> }));

vi.mock("@/lib/reading-api", () => ({ getUnitText: vi.fn(), getMaterialMedia: vi.fn(), materialMediaUrl: vi.fn() }));
vi.mock("@recogito/text-annotator", () => ({
  createTextAnnotator: (container: HTMLElement) => {
    // The marks lie where they belong only below this class.
    container.classList.add("r6o-annotatable");
    return {
      destroy: vi.fn(),
      on: vi.fn(),
      setAnnotations: (rows: typeof drawn.rows) => {
        drawn.rows = rows;
      },
    };
  },
  rangeToSelector: (range: Range, container: HTMLElement) => {
    const before = document.createRange();
    before.setStart(container, 0);
    before.setEnd(range.startContainer, range.startOffset);
    const start = before.toString().length;
    return { quote: range.toString(), start, end: start + range.toString().length };
  },
  getQuoteContext: () => ({ prefix: "", suffix: "" }),
}));

const PAGE = [
  "# 酶动力学",
  "方程写作 $v=\\frac{V_{max}[S]}{K_m+[S]}$，其中**最大速率**由[酶浓度](https://x.test/e)决定，写作 Vec\\<T>。",
  "| 底物 | Km | Vmax |\n| --- | --- | --- |\n| $S_1$ | 1.2 | 3.4 |",
  "结尾的一句话。",
].join("\n\n");
const mark = (quote: string, selectors: AnnotationItem["selectors"] = []): AnnotationItem => ({
  annotation_id: "m1", locator: 1, material_revision: 1, kind: "highlight", color: "yellow", quote, note: "",
  rects: [], source_anchor: "", selectors, author: "user", created_at: 1, updated_at: 1,
});

beforeEach(() => {
  drawn.rows = [];
  // jsdom lays nothing out.
  Range.prototype.getClientRects = () => [] as unknown as DOMRectList;
  vi.mocked(getMaterialMedia).mockResolvedValue([]);
  vi.mocked(getUnitText).mockResolvedValue({ locator: 1, unit: "section", text: PAGE });
});

async function open(annotations: AnnotationItem[] = [], onSelection = vi.fn()) {
  render(<TextUnitView materialId="page" unit="section" unitCount={1} contentFormat="web_markdown"
    annotations={annotations} jump={null} onSelection={onSelection} />);
  const article = await screen.findByRole("article");
  // The formulas come last.
  await waitFor(() => expect(article.querySelectorAll(".katex")).toHaveLength(2));
  return article;
}

function select(root: Node, from: string, to: string): void {
  const nodes: Text[] = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) nodes.push(walker.currentNode as Text);
  const start = nodes.find((node) => node.data.includes(from))!;
  const end = nodes.findLast((node) => node.data.includes(to))!;
  window.getSelection()!.setBaseAndExtent(start, start.data.indexOf(from), end, end.data.indexOf(to) + to.length);
}

it("draws a mark where it was made, also when the formulas before it arrive later", async () => {
  const article = await open([mark("结尾的一句话")]);
  await waitFor(() => expect(drawn.rows).toHaveLength(1));
  await waitFor(() => {
    const place = drawn.rows[0].target.selector[0];
    expect(article.textContent!.slice(place.start, place.end)).toBe("结尾的一句话");
  });
});

it("quotes a passage with each formula once, and remembers its place in the page", async () => {
  const onSelection = vi.fn();
  const article = await open([], onSelection);
  await waitFor(() => expect(article).toHaveTextContent("写作 Vec<T>。"));
  select(article, "方程写作", "由");
  fireEvent.mouseUp(article);
  const { quote, selectors } = onSelection.mock.lastCall![0];
  expect(quote).toBe("方程写作 $v=\\frac{V_{max}[S]}{K_m+[S]}$，其中最大速率由");
  const [exact, place] = selectors;
  expect(article.textContent!.slice(place.start, place.end)).toBe(exact.exact);
  expect(exact.exact).toContain("其中最大速率由");
});

it("keeps the numbers of neighbouring cells apart", async () => {
  const article = await open();
  select(article, "底物", "3.4");
  expect(textFromDomSelection(window.getSelection())).toBe("底物 Km Vmax\n$S_1$ 1.2 3.4");
});

it("marks the beginning of a passage that is longer than a mark may be", async () => {
  const long = "一二三四五六七八九十".repeat(300);
  vi.mocked(getUnitText).mockResolvedValue({ locator: 1, unit: "section", text: `${long}尾\n\n$x$ 与 $y$` });
  const onSelection = vi.fn();
  const article = await open([], onSelection);
  select(article, "一二", "尾");
  fireEvent.mouseUp(article);
  const { quote, selectors } = onSelection.mock.lastCall![0];
  expect(quote).toHaveLength(2000);
  expect(selectors).toEqual([
    { type: "TextQuoteSelector", exact: quote, prefix: "", suffix: long.slice(0, 10) },
    { type: "TextPositionSelector", start: selectors[1].start, end: selectors[1].start + 2000 },
  ]);
});

it("keeps the marks when the paper and the typeface change", async () => {
  const article = await open([mark("结尾的一句话")]);
  await waitFor(() => expect(article.querySelector(".r6o-annotatable")).toHaveTextContent("结尾的一句话"));
  fireEvent.click(screen.getByRole("button", { name: "Change reading theme" }));
  fireEvent.click(screen.getByRole("button", { name: /sans/i }));
  expect(article.className).toContain("font-sans");
  expect(article.querySelector(".r6o-annotatable")).toHaveTextContent("结尾的一句话");
});
