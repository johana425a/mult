import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import CoWriterWorkspace from "@/features/co-writer/components/CoWriterWorkspace";

const fetcher = vi.hoisted(() => vi.fn());

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));
vi.mock("@/lib/api", () => ({
  apiUrl: (path: string) => path,
  apiFetch: fetcher,
}));
vi.mock("@/components/common/MarkdownRenderer", () => ({ default: () => null }));
vi.mock("@/features/knowledge/api/catalog", () => ({
  listKnowledgeBases: vi.fn().mockResolvedValue([]),
}));
vi.mock("@/lib/co-writer-api", () => ({
  getCoWriterDocument: vi.fn().mockResolvedValue({
    id: "document-1",
    title: "Existing document",
    content: "Cells have membranes",
    updated_at: 1,
  }),
  updateCoWriterDocument: vi.fn().mockResolvedValue({}),
  exportCoWriterDocx: vi.fn(),
}));
vi.mock("@/hooks/useLLMOptions", () => ({
  useLLMOptions: () => ({
    options: [],
    activeDefault: null,
    loading: false,
    error: false,
    refresh: vi.fn(),
  }),
}));

beforeEach(() => {
  fetcher.mockReset();
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
});
afterEach(() => vi.unstubAllGlobals());

async function openDraft() {
  render(<CoWriterWorkspace docId="document-1" />);
  return (await screen.findByDisplayValue(
    "Cells have membranes",
  )) as HTMLTextAreaElement;
}

it("Bold keeps the selected words, from the button and from Ctrl+B", async () => {
  const editor = await openDraft();
  editor.setSelectionRange(0, 5);
  fireEvent.click(screen.getByRole("button", { name: "Bold" }));
  expect(editor).toHaveValue("**Cells** have membranes");

  // The words stay selected, so the same command takes the marks off again.
  await waitFor(() =>
    expect([editor.selectionStart, editor.selectionEnd]).toEqual([2, 7]),
  );
  fireEvent.keyDown(editor, { key: "b", ctrlKey: true });
  expect(editor).toHaveValue("Cells have membranes");
});

it("Escape closes the window over the draft and leaves the draft alone", async () => {
  const user = userEvent.setup();
  const editor = await openDraft();
  await user.click(screen.getByRole("button", { name: "Full Draft AI Edit" }));
  expect(
    screen.getByRole("dialog", { name: "Full Draft AI Edit" }),
  ).toBeInTheDocument();
  await waitFor(() =>
    expect(
      screen.getByPlaceholderText("Describe how you want the text edited..."),
    ).toHaveFocus(),
  );
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "Clear" }));
  expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  expect(editor).toHaveValue("Cells have membranes");
});

it("says inside the window what is missing", async () => {
  const user = userEvent.setup();
  await openDraft();
  await user.click(screen.getByRole("button", { name: "Full Draft AI Edit" }));
  await user.click(screen.getByRole("button", { name: "Apply" }));
  expect(screen.getByRole("dialog")).toHaveTextContent(
    "Please enter an editing instruction first.",
  );
  expect(fetcher).not.toHaveBeenCalled();
});

it("shortens the draft without asking for an instruction", async () => {
  fetcher.mockResolvedValueOnce({
    ok: true,
    json: async () => ({ edited_text: "Cells", operation_id: "1" }),
  });
  const user = userEvent.setup();
  const editor = await openDraft();
  await user.click(screen.getByRole("button", { name: "Full Draft AI Edit" }));
  await user.click(screen.getByRole("button", { name: "Shorten" }));
  await user.click(screen.getByRole("button", { name: "Apply" }));
  await waitFor(() => expect(editor).toHaveValue("Cells"));
  const [, init] = fetcher.mock.calls[0] as [string, RequestInit];
  expect(JSON.parse(String(init.body))).toMatchObject({
    action: "shorten",
    instruction: "Make the text shorter and keep every point.",
  });
});
