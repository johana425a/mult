import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import NotebookConsole from "@/components/notebook/NotebookConsole";
import type { NotebookRecordItem } from "@/lib/notebook-api";

const state = vi.hoisted(() => ({
  notebooks: [] as { id: string; name: string; record_count: number }[],
  records: [] as NotebookRecordItem[],
  add: vi.fn(),
  scrolled: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/components/common/MarkdownRenderer", () => ({
  default: ({ content }: { content: string }) => <div data-testid="text">{content}</div>,
}));
vi.mock("@/lib/ask-confirm", () => ({ askConfirm: vi.fn(async () => true) }));
vi.mock("@/lib/notebook-api", async (original) => ({
  ...(await original<typeof import("@/lib/notebook-api")>()),
  listNotebooks: vi.fn(async () => state.notebooks),
  getNotebook: vi.fn(async (id: string) => ({
    ...state.notebooks.find((notebook) => notebook.id === id),
    records: state.records,
  })),
  addNotebookNote: state.add,
}));

beforeEach(() => {
  state.notebooks = [{ id: "n1", name: "Enzymes", record_count: 0 }];
  state.records = [];
  state.add.mockReset();
  state.scrolled.mockReset();
  Element.prototype.scrollIntoView = state.scrolled;
});
afterEach(() => {
  cleanup();
  window.sessionStorage.clear();
});

const field = (name: string) => screen.getByLabelText(name, { selector: "input, textarea" });

async function startWriting() {
  // An empty notebook offers it in its middle, too.
  const [button] = await screen.findAllByRole("button", { name: "Write a note" });
  fireEvent.click(button);
  return field("Body") as HTMLTextAreaElement;
}

it("keeps a note the learner writes, and opens it", async () => {
  state.add.mockImplementation(async (_id: string, note: { title: string; text: string }) => ({
    id: "r1",
    type: "note",
    title: note.title,
    summary: "Km",
    user_query: "",
    output: note.text,
  }));
  render(<NotebookConsole initialNotebookId="n1" />);
  const text = await startWriting();
  expect(document.activeElement).toBe(text);
  expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);

  fireEvent.change(text, { target: { value: "\n## Km\n\nHalf of Vmax." } });
  fireEvent.keyDown(text, { key: "Enter", ctrlKey: true });
  await waitFor(() => expect(state.add).toHaveBeenCalledTimes(1));
  // Without a title the first line gives it.
  expect(state.add).toHaveBeenCalledWith("n1", { title: "Km", text: "## Km\n\nHalf of Vmax." });

  const row = await screen.findByRole("button", { name: /Note\s*Km/, expanded: true });
  expect(row).toBeTruthy();
  expect((await screen.findByTestId("text")).textContent).toBe("## Km\n\nHalf of Vmax.");
  expect(state.scrolled).toHaveBeenCalled();
  expect(screen.queryByLabelText("Body", { selector: "textarea" })).toBeNull();
});

it("loses nothing when the note could not be stored or the page was left", async () => {
  state.add.mockRejectedValue(new Error("Request failed: 500"));
  const view = render(<NotebookConsole initialNotebookId="n1" />);
  fireEvent.change(await startWriting(), { target: { value: "Half of Vmax." } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await screen.findByRole("alert");
  expect((field("Body") as HTMLTextAreaElement).value).toBe("Half of Vmax.");
  view.unmount();

  render(<NotebookConsole initialNotebookId="n1" />);
  expect((await startWriting()).value).toBe("Half of Vmax.");
  // Thrown away on purpose it is gone.
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByLabelText("Body", { selector: "textarea" })).toBeNull());
  expect((await startWriting()).value).toBe("");
});

it("offers a first notebook where the page says there is none", async () => {
  state.notebooks = [];
  render(<NotebookConsole />);
  await screen.findByText("No notebooks yet");
  const middle = screen.getAllByRole("button", { name: "New notebook" }).at(-1);
  fireEvent.click(middle as HTMLElement);
  expect(document.activeElement).toBe(screen.getByPlaceholderText("Notebook name"));
});

it("opens the record that the address names", async () => {
  state.records = ["r1", "r2"].map((id) => ({
    id,
    type: "chat",
    title: `Record ${id}`,
    summary: "A summary of its own.",
    user_query: "",
    output: `Text of ${id}`,
  }));
  const view = render(<NotebookConsole initialNotebookId="n1" initialRecordId="r2" />);
  expect((await screen.findByTestId("text")).textContent).toBe("Text of r2");
  await waitFor(() => expect(state.scrolled).toHaveBeenCalledTimes(1));
  screen.getByText("A summary of its own.");

  // A second notice while the page is open.
  view.rerender(<NotebookConsole initialNotebookId="n1" initialRecordId="r1" />);
  expect((await screen.findByTestId("text")).textContent).toBe("Text of r1");
  expect(within(screen.getByRole("navigation")).getByText("Enzymes")).toBeTruthy();
});
