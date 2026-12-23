import React from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import FigureBlock from "@/app/(workspace)/learning/books/components/blocks/FigureBlock";
import SectionBlock from "@/app/(workspace)/learning/books/components/blocks/SectionBlock";
import { shortLabel } from "@/app/(workspace)/learning/books/components/PageOutlineNav";
import type { Block } from "@/lib/book-types";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("@/components/common/MarkdownRenderer", () => ({
  default: ({ content }: { content: string }) => <div data-testid="markdown">{content}</div>,
}));
vi.mock("@/components/visualize/VisualizationViewer", () => ({
  default: ({ result }: { result: { presentation: { alt_text: string } } }) => (
    <img alt={result.presentation.alt_text} />
  ),
}));
afterEach(cleanup);

/** Written for the one who writes the block; cut to one line it read "D[ES]/DT ≈ 0". */
const BRIEF = "从 E + S ⇌ ES → E + P 出发，说明初速阶段为何可忽略产物逆反应，以及为何可令 d[ES]/dt ≈ 0";

const block = (fields: Partial<Block>): Block =>
  ({ id: "blk_1", type: "section", status: "ready", title: "", params: {}, payload: {}, ...fields }) as Block;

it("opens a section with its heading and not with the brief for its author", () => {
  const { container } = render(
    <SectionBlock
      block={block({
        title: "米氏方程的推导",
        params: { focus: BRIEF },
        payload: { focus: BRIEF, intro: "先看机理。", key_takeaway: "$K_m$ 不是解离常数。", subsections: [] },
      })}
    />,
  );
  expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent("米氏方程的推导");
  expect(container).not.toHaveTextContent("说明初速阶段");
  // Formulas are drawn, also in the last line.
  expect(screen.getAllByTestId("markdown").at(-1)).toHaveTextContent("$K_m$ 不是解离常数。");
});

it("tells the reader below a figure what it shows", () => {
  const svg = { language: "svg", content: "<svg/>" };
  const brief = "以「酶降低能垒」为标题叠加两条路径。让学习者直观看出峰高不同。";
  const figure = (payload: Record<string, unknown>) =>
    render(<FigureBlock block={block({ type: "figure", title: "能垒与平衡", payload: { code: svg, ...payload } })} />);

  figure({ description: brief, caption: "两条路径的起点和终点相同，只有峰高不同。" });
  expect(screen.getByTestId("markdown")).toHaveTextContent("两条路径的起点和终点相同");
  expect(screen.queryByText(/让学习者/)).toBeNull();
  cleanup();

  figure({ description: brief, caption: "" });
  expect(screen.queryByTestId("markdown")).toBeNull();
  expect(screen.getByRole("img")).toHaveAccessibleName("能垒与平衡");
  cleanup();

  // A book from before there were captions keeps the words it had.
  figure({ description: brief });
  expect(screen.getByTestId("markdown")).toHaveTextContent("以「酶降低能垒」为标题");
});

it("names the parts of a page by their headings", () => {
  const label = (fields: Partial<Block>) => shortLabel(block(fields), "章节", (key) => key);
  expect(label({ title: "米氏方程的推导", params: { focus: BRIEF } })).toBe("米氏方程的推导");
  // Books that were written before the blocks had titles:
  const written = { subsections: [{ heading: "" }, { heading: "最简机理与初速条件" }] };
  expect(label({ params: { focus: BRIEF, role: "core" }, payload: written })).toBe("最简机理与初速条件");
  expect(label({ params: { focus: BRIEF, role: "core" } })).toBe("章节 · Core content");
  expect(label({ params: { focus: "Km 与 Vmax" }, payload: written })).toBe("Km 与 Vmax");
});
