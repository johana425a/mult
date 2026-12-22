import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import LearningCapturePanel from "@/app/(workspace)/learning/books/components/LearningCapturePanel";
import SelectionCapture from "@/app/(workspace)/learning/books/components/SelectionCapture";
import type { LearningCapture } from "@/lib/book-types";
import { learningCaptureNote } from "@/lib/learning-capture-note";
import { textFromDomSelection } from "@/lib/selection-tutor";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const capture = (changes: Partial<LearningCapture> = {}) =>
  ({
    id: "c1",
    book_id: "bk",
    page_id: "pg",
    block_id: "b1",
    source_text: "酶降低活化能。\n$K_m$ 不变。",
    source_locator: "/books/bk/pages/pg/blocks/b1",
    book_title: "酶学入门",
    chapter_title: "活性中心",
    user_note: "",
    status: "captured",
    ...changes,
  }) as LearningCapture;

function select(node: Node) {
  const range = document.createRange();
  range.selectNodeContents(node);
  range.getClientRects = () => [new DOMRect(200, 100, 80, 20)] as never;
  const selection = window.getSelection()!;
  selection.removeAllRanges();
  selection.addRange(range);
}

const frame = () => act(() => new Promise<void>((done) => requestAnimationFrame(() => done())));

describe("highlights in a book", () => {
  it("offers to save where the text is selected", async () => {
    const container = document.body.appendChild(document.createElement("div"));
    container.innerHTML = "<p>酶降低活化能</p>";
    const outside = document.body.appendChild(document.createElement("p"));
    outside.textContent = "目录";
    const onCapture = vi.fn();
    render(<SelectionCapture container={container} onCapture={onCapture} />);

    select(outside);
    fireEvent.mouseUp(document);
    await frame();
    expect(screen.queryByText("Save selection")).toBeNull();

    select(container);
    fireEvent.mouseUp(document);
    await frame();
    const button = screen.getByText("Save selection");
    // The press itself would drop the selection.
    expect(fireEvent.mouseDown(button)).toBe(false);
    fireEvent.click(button);
    expect(onCapture).toHaveBeenCalledOnce();
    expect(screen.queryByText("Save selection")).toBeNull();
  });

  it("keeps formulas as they were written", () => {
    const text = document.body.appendChild(document.createElement("div"));
    text.innerHTML =
      '<p>常数 <span class="katex"><math><annotation encoding="application/x-tex">K_m</annotation></math><span>Km</span></span></p><p>不变。</p>';
    select(text);
    expect(textFromDomSelection(window.getSelection())).toBe(
      "常数 $K_m$\n不变。",
    );
  });

  it("makes a note that says where it is from", () => {
    const note = learningCaptureNote(capture(), (key, values) =>
      Object.entries(values ?? {}).reduce(
        (text, [name, value]) => text.replace(`{{${name}}}`, value),
        key,
      ),
    );
    expect(note.recordType).toBe("reading");
    expect(note.title).toBe("酶降低活化能。");
    expect(note.output).toBe(
      "> 酶降低活化能。\n> $K_m$ 不变。\n\nFrom 酶学入门, 活性中心",
    );
  });

  it("lets a highlight go into a notebook, unless it was dismissed", () => {
    const onSave = vi.fn();
    const panel = (status: LearningCapture["status"]) => (
      <LearningCapturePanel
        captures={[capture({ status })]}
        loading={false}
        onSave={onSave}
        onReject={vi.fn()}
      />
    );
    const { rerender } = render(panel("captured"));
    fireEvent.click(screen.getByText("Save to Notebook"));
    expect(onSave).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByText("All"));
    rerender(panel("approved"));
    expect(screen.getByText("Save to Notebook")).toBeTruthy();
    rerender(panel("rejected"));
    expect(screen.queryByText("Save to Notebook")).toBeNull();
  });
});
