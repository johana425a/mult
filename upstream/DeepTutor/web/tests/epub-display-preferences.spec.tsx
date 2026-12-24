import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";

initI18n("en");

const fixture = vi.hoisted(() => {
  const rendition = {
    display: vi.fn(async (_target?: string) => undefined),
    currentLocation: vi.fn(() => ({ start: { cfi: "epubcfi(/6/2)" } })),
    next: vi.fn(async () => undefined),
    prev: vi.fn(async () => undefined),
    resize: vi.fn(),
    spread: vi.fn(),
    destroy: vi.fn(),
    on: vi.fn(),
    off: vi.fn(),
    annotations: { highlight: vi.fn(), remove: vi.fn() },
    hooks: { content: { register: vi.fn() } },
    themes: {
      registerCss: vi.fn(),
      select: vi.fn(),
      fontSize: vi.fn(),
      override: vi.fn(),
    },
  };
  return {
    rendition,
    locations: {
      generate: vi.fn(async () => []),
      percentageFromCfi: vi.fn((): number | null => null),
    },
    renderTo: vi.fn(() => rendition),
    apiFetch: vi.fn(async () => ({
      ok: true,
      arrayBuffer: async () => new ArrayBuffer(8),
    })),
  };
});

vi.mock("epubjs", () => ({
  default: () => ({
    open: async () => undefined,
    ready: Promise.resolve(),
    renderTo: fixture.renderTo,
    spine: { get: () => ({ href: "one.xhtml" }) },
    locations: fixture.locations,
    destroy: vi.fn(),
  }),
}));
vi.mock("@/lib/api", () => ({ apiFetch: fixture.apiFetch }));
vi.mock("@/lib/reading-api", () => ({
  rawMaterialUrl: () => "/api/reading/materials/book/raw",
  renderMaterialUrl: () => "/api/reading/materials/book/render",
  getReadingPosition: async () => ({ locator: 1 }),
  saveReadingPosition: vi.fn(async () => undefined),
}));

import { EpubDocumentView } from "@/components/reading/EpubDocumentView";

let publisherParagraph: HTMLParagraphElement | null = null;
let themeStyle: HTMLStyleElement | null = null;

beforeEach(() => {
  fixture.locations.percentageFromCfi.mockReturnValue(null);
  fixture.rendition.currentLocation.mockReturnValue({
    start: { cfi: "epubcfi(/6/2)" },
  });
  fixture.rendition.themes.registerCss.mockReset();
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({
    x: 0,
    y: 0,
    top: 0,
    left: 0,
    right: 900,
    bottom: 600,
    width: 900,
    height: 600,
    toJSON: () => ({}),
  });
});

afterEach(() => {
  publisherParagraph?.remove();
  themeStyle?.remove();
  publisherParagraph = null;
  themeStyle = null;
});

it("opens EPUB in single-page mode and keeps the CFI when switching spreads", async () => {
  render(
    <EpubDocumentView
      materialId="book"
      unitCount={1}
      unitRefs={[]}
      annotations={[]}
      jump={null}
      onSelection={() => undefined}
    />,
  );

  await waitFor(() =>
    expect(fixture.renderTo).toHaveBeenCalledWith(
      expect.any(Element),
      expect.objectContaining({ spread: "none" }),
    ),
  );
  fireEvent.click(screen.getByRole("button", { name: "Switch to two-page spread" }));

  await waitFor(() => expect(fixture.rendition.spread).toHaveBeenCalledWith("auto"));
  await waitFor(() =>
    expect(fixture.rendition.resize).toHaveBeenCalledWith(900, 600),
  );
  expect(fixture.rendition.display).toHaveBeenCalledWith("epubcfi(/6/2)");
  expect(JSON.parse(localStorage.getItem("dt.reader.textPreferences") || "{}"))
    .toMatchObject({ spreadMode: "auto" });
});

it("turns pages with arrows that show on the white paper of a book in a dark app", async () => {
  render(<EpubDocumentView materialId="book" unitCount={1} unitRefs={[]} annotations={[]}
    jump={null} onSelection={() => undefined} />);
  await waitFor(() => expect(fixture.rendition.display).toHaveBeenCalled());
  const next = screen.getByRole("button", { name: "Next page" });
  // Ink and ground of the app together: the ink alone was white on white.
  expect(next).toHaveClass("bg-[var(--card)]", "text-[var(--foreground)]");
  fireEvent.click(next);
  await waitFor(() => expect(fixture.rendition.next).toHaveBeenCalled());
  fireEvent.click(screen.getByRole("button", { name: "Previous page" }));
  await waitFor(() => expect(fixture.rendition.prev).toHaveBeenCalled());
});

it("resolves outline anchors through epub.js spine-relative hrefs", async () => {
  const props = {
    materialId: "book",
    unitCount: 1,
    unitRefs: [],
    annotations: [],
    jump: null,
    onSelection: () => undefined,
  };
  const { rerender } = render(<EpubDocumentView {...props} />);
  await waitFor(() => expect(fixture.renderTo).toHaveBeenCalled());

  rerender(
    <EpubDocumentView
      {...props}
      headingJump={{
        id: "publisher-anchor",
        nonce: 1,
        locator: 1,
        sourceHref: "OEBPS/one.xhtml",
      }}
    />,
  );

  await waitFor(() =>
    expect(fixture.rendition.display).toHaveBeenCalledWith(
      "one.xhtml#publisher-anchor",
    ),
  );
  expect(fixture.rendition.display).not.toHaveBeenCalledWith(
    "OEBPS/one.xhtml#publisher-anchor",
  );
});

it("overrides a publisher's explicit paragraph and span ink and font", async () => {
  publisherParagraph = document.createElement("p");
  publisherParagraph.style.cssText =
    "font-family: monospace; font-size: 11px; color: #000";
  publisherParagraph.innerHTML =
    '<span style="font-family: monospace; font-size: 11px; color: #000">Publisher text</span>';
  document.body.appendChild(publisherParagraph);
  themeStyle = document.createElement("style");
  document.head.appendChild(themeStyle);
  fixture.rendition.themes.registerCss.mockImplementation((_name, css) => {
    themeStyle!.textContent = css;
  });
  localStorage.setItem(
    "dt.reader.textPreferences",
    JSON.stringify({ fontSize: 23, serif: false, readerTheme: "night", spreadMode: "auto" }),
  );
  render(
    <EpubDocumentView
      materialId="book"
      unitCount={1}
      unitRefs={[]}
      annotations={[]}
      jump={null}
      onSelection={() => undefined}
    />,
  );

  await waitFor(() =>
    expect(fixture.renderTo).toHaveBeenCalledWith(
      expect.any(Element),
      expect.objectContaining({ spread: "auto" }),
    ),
  );
  const publisherSpan = publisherParagraph.querySelector("span")!;
  await waitFor(() =>
    expect(getComputedStyle(publisherSpan).color).toBe("rgb(232, 229, 223)"),
  );
  expect(getComputedStyle(publisherParagraph).fontFamily).toContain("ui-sans-serif");
  expect(getComputedStyle(publisherSpan).fontFamily).toContain("ui-sans-serif");
  expect(getComputedStyle(publisherSpan).fontSize).toBe("23px");
  expect(fixture.rendition.themes.fontSize).toHaveBeenCalledWith("23px");
  fireEvent.click(screen.getByRole("button", { name: "Reset reading display" }));
  await waitFor(() =>
    expect(getComputedStyle(publisherSpan).color).toBe("rgb(0, 0, 0)"),
  );
  expect(JSON.parse(localStorage.getItem("dt.reader.textPreferences") || "{}"))
    .toMatchObject({ fontSize: 17, readerTheme: "auto", spreadMode: "none" });
});

it("keeps raised signs raised, and leaves nothing pale on the paper of the night", async () => {
  publisherParagraph = document.createElement("p");
  publisherParagraph.innerHTML =
    '约 10<sup>-7</sup><h2 style="color: #003366">标题</h2><table><tr><td style="background-color: #fff; color: #000">格</td></tr></table><b>粗</b>';
  document.body.appendChild(publisherParagraph);
  themeStyle = document.createElement("style");
  document.head.appendChild(themeStyle);
  fixture.rendition.themes.registerCss.mockImplementation((_name, css) => {
    themeStyle!.textContent = css;
  });
  localStorage.setItem("dt.reader.textPreferences", JSON.stringify({ readerTheme: "night" }));
  render(<EpubDocumentView materialId="book" unitCount={1} unitRefs={[]} annotations={[]}
    jump={null} onSelection={() => undefined} />);
  const styleOf = (tag: string) => getComputedStyle(publisherParagraph!.querySelector(tag)!);
  await waitFor(() => expect(styleOf("h2").color).toBe("rgb(232, 229, 223)"));
  expect(styleOf("sup").verticalAlign).not.toBe("baseline");
  expect(styleOf("b").verticalAlign).toBe("baseline");
  expect(styleOf("td").color).toBe("rgb(232, 229, 223)");
  expect(styleOf("td").backgroundColor).toBe("rgba(0, 0, 0, 0)");
});

it("drops a previous book's pending CFI before the next book relayout", async () => {
  const onSelection = () => undefined;
  const props = {
    unitCount: 1,
    unitRefs: [],
    annotations: [],
    jump: null,
    onSelection,
  };
  fixture.rendition.currentLocation.mockReturnValue({
    start: { cfi: "epubcfi(/6/old-book)" },
  });
  const { rerender } = render(
    <EpubDocumentView materialId="old-book" {...props} />,
  );
  await waitFor(() => expect(fixture.renderTo).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole("button", { name: "Switch to two-page spread" }));
  await waitFor(() => expect(fixture.rendition.spread).toHaveBeenCalledWith("auto"));
  const oldCfiDisplays = fixture.rendition.display.mock.calls.filter(
    ([cfi]) => cfi === "epubcfi(/6/old-book)",
  ).length;

  fixture.rendition.currentLocation.mockReturnValue({
    start: { cfi: "epubcfi(/6/new-book)" },
  });
  rerender(<EpubDocumentView materialId="new-book" {...props} />);
  await waitFor(() => expect(fixture.renderTo).toHaveBeenCalledTimes(2));
  await waitFor(() =>
    expect(fixture.rendition.display).toHaveBeenLastCalledWith(
      "epubcfi(/6/new-book)",
    ),
  );
  expect(
    fixture.rendition.display.mock.calls.filter(
      ([cfi]) => cfi === "epubcfi(/6/old-book)",
    ),
  ).toHaveLength(oldCfiDisplays);
});

it("reports CFI progress inside the final chapter, including one-chapter books (#1673)", async () => {
  const progress = vi.fn();
  const visible = vi.fn();
  render(<EpubDocumentView materialId="book" unitCount={1}
    unitRefs={[{ locator: 1, source_href: "one.xhtml", title: "Only chapter" }]}
    annotations={[]} jump={null} onSelection={() => undefined}
    onProgressChange={progress} onVisibleLocatorChange={visible} />);
  await waitFor(() => expect(fixture.locations.generate).toHaveBeenCalledWith(1600));
  const relocated = fixture.rendition.on.mock.calls.find(([event]) => event === "relocated")?.[1] as unknown as (location: unknown) => void;
  fixture.locations.percentageFromCfi.mockReturnValue(0.32);
  relocated({ start: { href: "one.xhtml", cfi: "epubcfi(/6/2)", percentage: 0.32 }, atEnd: false });
  expect(visible).toHaveBeenLastCalledWith(1);
  expect(progress).toHaveBeenLastCalledWith(0.32);
  fixture.locations.percentageFromCfi.mockReturnValue(null);
  relocated({ start: { href: "one.xhtml", cfi: "epubcfi(/6/2)" } });
  expect(progress).toHaveBeenLastCalledWith(null);
  relocated({ start: { href: "one.xhtml", cfi: "epubcfi(/6/2)" }, atEnd: true });
  expect(progress).toHaveBeenLastCalledWith(1);
});

it("shows the saved marks and goes to a citation that arrived before the book was open", async () => {
  fixture.rendition.display.mockClear();
  fixture.rendition.annotations.highlight.mockClear();
  render(<EpubDocumentView materialId="book" unitCount={1}
    unitRefs={[]} onSelection={() => undefined}
    annotations={[{
      annotation_id: "mark-1", locator: 1, material_revision: 1, kind: "highlight", color: "yellow",
      quote: "cell", note: "", rects: [], source_anchor: "epubcfi(/6/2!/4/2)", author: "user", created_at: 1, updated_at: 1,
    }]}
    jump={{ locator: 1, nonce: 1 }} />);
  await waitFor(() => expect(fixture.rendition.annotations.highlight).toHaveBeenCalledWith(
    "epubcfi(/6/2!/4/2)", expect.anything(), expect.any(Function), "dt-epub-annotation-mark-1", expect.anything(),
  ));
  // First the place where the book was left, then the cited one.
  expect(fixture.rendition.display.mock.calls.length).toBeGreaterThanOrEqual(2);
});
