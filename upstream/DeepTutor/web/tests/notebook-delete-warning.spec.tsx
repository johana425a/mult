import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import NotebookConsole from "@/components/notebook/NotebookConsole";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) =>
      key.replace(/\{\{(\w+)\}\}/g, (_match, name) => String(values?.[name])),
  }),
}));
vi.mock("@/components/notebook/NotebookRecordRow", () => ({ default: () => null }));
vi.mock("@/components/notebook/useNotebookLibrary", () => ({
  useNotebookLibrary: () => ({
    notebooks: [{ id: "n1", name: "酶学", record_count: 2 }],
    selectedId: "n1",
    // What the server gives for one notebook: its records and no count.
    selected: { id: "n1", name: "酶学", records: [{ id: "a" }, { id: "b" }] },
    loading: false,
    detailLoading: false,
    error: null,
    detailError: null,
  }),
}));

it("says how many records go with the notebook", () => {
  render(<NotebookConsole initialNotebookId="n1" />);
  fireEvent.click(screen.getByRole("button", { name: "Delete notebook" }));
  expect(
    screen.getByText('"酶学" and its 2 records will be deleted. This cannot be undone.'),
  ).toBeVisible();
});
