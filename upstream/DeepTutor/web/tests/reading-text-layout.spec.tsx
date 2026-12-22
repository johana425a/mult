import React from "react";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { TextUnitView } from "@/components/reading/TextUnitView";
import { getMaterialMedia, getUnitText } from "@/lib/reading-api";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/lib/reading-api", () => ({
  getUnitText: vi.fn(),
  getMaterialMedia: vi.fn(),
  materialMediaUrl: (_id: string, name: string) => `/media/${name}`,
}));
vi.mock("@/components/common/RichMarkdownRenderer", () => ({ default: () => null }));
vi.mock("@recogito/text-annotator", () => ({
  createTextAnnotator: () => ({ destroy: vi.fn(), setAnnotations: vi.fn(), on: vi.fn() }),
}));

const SECTION = [
  "# 细胞生物学",
  "",
  "## 内膜系统",
  "",
  "内质网与高尔基体相连。",
  "",
  "它们合成并运输蛋白质。",
  "",
  "细胞器\t膜",
  "线粒体\t双层",
].join("\n");

function open(text: string) {
  vi.mocked(getUnitText).mockResolvedValue({ text, locator: 1 } as never);
  vi.mocked(getMaterialMedia).mockResolvedValue([] as never);
  render(
    <TextUnitView
      materialId="m1"
      unit="section"
      unitCount={1}
      annotations={[]}
      jump={null}
      onSelection={() => undefined}
    />,
  );
}

/** What is painted: everything that no collapsed marker holds. */
function painted(article: HTMLElement): string {
  const copy = article.cloneNode(true) as HTMLElement;
  copy.querySelectorAll('[aria-hidden="true"]').forEach((node) => node.remove());
  return copy.textContent ?? "";
}

describe("the text of a section", () => {
  beforeEach(() => vi.clearAllMocks());

  it("has headings larger than its words, without holes around them", async () => {
    open(SECTION);
    const title = await screen.findByRole("heading", { level: 1 });
    expect(title.className).toContain("text-[1.4em]");
    expect(painted(screen.getByRole("article"))).toBe(
      "细胞生物学内膜系统内质网与高尔基体相连。\n\n它们合成并运输蛋白质。细胞器膜线粒体双层",
    );
  });

  it("keeps every character, because saved highlights count them", async () => {
    open(SECTION);
    await screen.findByRole("heading", { level: 1 });
    expect(screen.getByRole("article").textContent).toBe(SECTION);
  });
});
