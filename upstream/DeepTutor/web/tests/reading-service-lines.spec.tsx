import React from "react";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { TextUnitView } from "@/components/reading/TextUnitView";
import { getMaterialMedia, getUnitText } from "@/lib/reading-api";
import {
  hasReadingNotes,
  outlineTitle,
  readerServiceLines,
  withoutServiceLines,
} from "@/lib/reading-service-lines";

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

// What earlier versions stored for the first slide of a file.
const SLIDE = [
  "--- Slide 1 ---",
  "线粒体",
  "",
  "[Document reading notes]",
  "- PPTX returns text, tables, notes, and embedded images.",
  "- Image content is pending. Use read_document_image with the selected model.",
  "[Image 1: source-a6.png]",
].join("\n");

const t = (key: string, values?: Record<string, unknown>) =>
  key.replace(/{{(\w+)}}/g, (_, name) => String(values?.[name]));

function open(text: string) {
  vi.mocked(getUnitText).mockResolvedValue({ locator: 1, unit: "slide", text });
  render(
    <TextUnitView materialId="m" unit="slide" unitCount={1} annotations={[]} jump={null} onSelection={vi.fn()} />,
  );
}

/** What is painted: everything that no collapsed marker holds. */
function painted(article: HTMLElement): string {
  const copy = article.cloneNode(true) as HTMLElement;
  copy.querySelectorAll('[aria-hidden="true"]').forEach((node) => node.remove());
  return copy.textContent?.trim() ?? "";
}

describe("Lines the import writes for the model", () => {
  beforeEach(() => {
    vi.mocked(getMaterialMedia).mockResolvedValue([
      { name: "source-a6.png", locator: 1, mime: "image/png", bytes: 3 },
    ]);
  });

  it("are not shown, and the text a highlight refers to stays whole", async () => {
    open(SLIDE);
    await screen.findByRole("img");
    const article = screen.getByRole("article");
    expect(painted(article)).toBe("线粒体");
    expect(article.textContent).toBe(SLIDE);
    expect(screen.getAllByRole("img")).toHaveLength(1);
    expect(article.contains(screen.getByRole("img"))).toBe(true);
  });

  it("leave one line that says what may be missing", async () => {
    open(SLIDE);
    expect(await screen.findByText(/check them against the original file/)).toBeTruthy();
  });

  it("say nothing when the file was read completely", async () => {
    open("## 内膜\n\n折叠成嵴。");
    await screen.findByText("内膜");
    expect(screen.queryByText(/check them against the original file/)).toBeNull();
  });

  it("name the speaker's notes in the learner's language", async () => {
    open("嵴\n[Speaker notes]\n提醒学生看图");
    const article = await screen.findByRole("article");
    expect(painted(article)).toBe("嵴\n\n提醒学生看图");
    expect(article.querySelector('[data-label="Speaker notes"]')).toBeTruthy();
  });

  it("keep a document's own lists and brackets", () => {
    const text = "[注意]\n- 第一点\n--- 分隔 ---";
    expect(readerServiceLines(text).size).toBe(0);
    expect(withoutServiceLines(text)).toBe(text);
    expect(hasReadingNotes(text)).toBe(false);
  });

  it("never become the name of a place in the outline", () => {
    expect(outlineTitle(t, "slide", { title: "--- Slide 2 ---", locator: 2 })).toBe("Slide 2");
    expect(outlineTitle(t, "section", { title: "[Source location: paragraph=3]", locator: 3 })).toBe("Section 3");
    expect(outlineTitle(t, "section", { title: "溶酶体", locator: 1 })).toBe("溶酶体");
  });
});
