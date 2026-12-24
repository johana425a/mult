import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import NotebookRecordRow from "@/components/notebook/NotebookRecordRow";
import NotebookSelector from "@/components/notebook/NotebookSelector";

vi.mock("@/components/common/MarkdownRenderer", () => ({ default: () => null }));

// A summary stands in one line of plain text, where nothing draws a formula.
const record = {
  id: "record-1",
  type: "chat" as const,
  title: "米氏方程",
  summary: "$K_m$ 越小，亲和力越大；$[S] \\ll K_m$ 时近似一级反应。",
  user_query: "",
  output: "别的正文。",
  timestamp: "2026-12-23T00:00:00Z",
};
const readable = "Km 越小，亲和力越大；[S] ≪ Km 时近似一级反应。";

it("writes the formulas of a note's summary out in the picker", () => {
  render(
    <NotebookSelector
      notebooks={[{ id: "book", name: "生化", record_count: 1 } as never]}
      expandedNotebooks={new Set(["book"])}
      notebookRecordsMap={new Map([["book", [record as never]]])}
      selectedRecords={new Map()}
      loadingNotebooks={false}
      loadingRecordsFor={new Set()}
      isLoading={false}
      onToggleExpanded={vi.fn()}
      onToggleRecord={vi.fn()}
      onSelectAll={vi.fn()}
      onDeselectAll={vi.fn()}
      onClearAll={vi.fn()}
      onCreateSession={vi.fn()}
    />,
  );
  expect(screen.getByText(readable)).toBeVisible();
});

it("writes them out above the text of an open note", () => {
  render(
    <NotebookRecordRow
      record={record}
      notebooks={[]}
      currentNotebookId="book"
      expanded
      onToggle={vi.fn()}
      onEdit={vi.fn()}
      onDelete={vi.fn()}
      onRelocate={vi.fn()}
      onOpenSession={vi.fn()}
    />,
  );
  expect(screen.getByText(readable)).toBeVisible();
});
