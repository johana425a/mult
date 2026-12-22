import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import SaveToNotebookModal, {
  type NotebookSaveMessage,
} from "@/components/notebook/SaveToNotebookModal";

const state = vi.hoisted(() => ({
  bodies: [] as Record<string, unknown>[],
  signals: [] as (AbortSignal | null | undefined)[],
  stream: null as ReadableStreamDefaultController<Uint8Array> | null,
}));

vi.mock("react-i18next", () => {
  const t = (key: string) => key;
  const i18n = { language: "en", resolvedLanguage: "en" };
  return { useTranslation: () => ({ t, i18n }) };
});
vi.mock("@/lib/notebook-api", () => ({
  listNotebooks: vi.fn(async () => [
    { id: "nb-1", name: "Biology" },
    { id: "nb-2", name: "Chemistry" },
  ]),
  createNotebook: vi.fn(),
}));
vi.mock("@/lib/api", () => ({
  apiUrl: (url: string) => url,
  apiFetch: vi.fn(async (_url: string, init: RequestInit) => {
    state.bodies.push(JSON.parse(String(init.body)));
    state.signals.push(init.signal);
    return new Response(
      new ReadableStream({
        start(controller) {
          state.stream = controller;
        },
      }),
      { headers: { "Content-Type": "text/event-stream" } },
    );
  }),
}));

const payload = {
  recordType: "chat" as const,
  title: "Enzymes",
  userQuery: "What is Km?",
  output: "Km is a concentration.",
};

function send(event: Record<string, unknown>) {
  state.stream?.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`));
}

async function save(...names: string[]) {
  const dialog = await screen.findByRole("dialog", { name: "Save to Notebook" });
  for (const name of names) fireEvent.click(await within(dialog).findByText(name));
  fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(state.stream).not.toBeNull());
  return dialog;
}

beforeEach(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
});

afterEach(() => {
  cleanup();
  state.bodies = [];
  state.signals = [];
  state.stream = null;
  vi.unstubAllGlobals();
});

it("reports the save before the summary is written, and does not save twice", async () => {
  const onSaved = vi.fn();
  const onClose = vi.fn();
  render(<SaveToNotebookModal open payload={payload} onClose={onClose} onSaved={onSaved} />);
  const dialog = await save("Biology");

  send({ type: "saved", success: true, summary: "Km is", added_to_notebooks: ["nb-1"] });
  expect(await within(dialog).findByRole("status")).toBeTruthy();
  expect(onSaved).toHaveBeenCalledTimes(1);
  expect(onClose).not.toHaveBeenCalled();
  expect(
    (within(dialog).getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled,
  ).toBe(true);

  send({ type: "summary_chunk", content: "The meaning of Km." });
  send({ type: "result", summary: "The meaning of Km.", added_to_notebooks: ["nb-1"] });
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  expect(onSaved).toHaveBeenCalledTimes(1);
});

it("closes without an error when only the summary is lost", async () => {
  const onClose = vi.fn();
  render(<SaveToNotebookModal open payload={payload} onClose={onClose} />);
  await save("Biology");
  send({ type: "saved", success: true, summary: "Km is", added_to_notebooks: ["nb-1"] });
  state.stream?.close();
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
});

it("tries only the notebook that refused the first time", async () => {
  render(<SaveToNotebookModal open payload={payload} onClose={() => {}} />);
  const dialog = await save("Biology", "Chemistry");
  const event = { summary: "Km is", added_to_notebooks: ["nb-1"] };
  send({ type: "saved", success: true, ...event });
  send({ type: "result", success: true, ...event });
  await within(dialog).findByText("Could not save to: {{names}}");

  await waitFor(() =>
    expect(
      (within(dialog).getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled,
    ).toBe(false),
  );
  fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(state.bodies).toHaveLength(2));
  expect(state.bodies[1].notebook_ids).toEqual(["nb-2"]);
});

it("can save again after it was closed during a save", async () => {
  const view = render(<SaveToNotebookModal open payload={payload} onClose={() => {}} />);
  await save("Biology");
  view.rerender(<SaveToNotebookModal open={false} payload={payload} onClose={() => {}} />);
  expect(state.signals[0]?.aborted).toBe(true);
  view.rerender(<SaveToNotebookModal open payload={payload} onClose={() => {}} />);
  const dialog = await screen.findByRole("dialog", { name: "Save to Notebook" });
  fireEvent.click(await within(dialog).findByText("Biology"));
  expect(
    (within(dialog).getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled,
  ).toBe(false);
});

it("keeps the choices while the conversation behind it goes on", async () => {
  const messages: NotebookSaveMessage[] = [
    { role: "user", content: "What is Km?" },
    { role: "assistant", content: "Km is a concentration." },
  ];
  const view = render(
    <SaveToNotebookModal open payload={payload} messages={messages} onClose={() => {}} />,
  );
  const dialog = await screen.findByRole("dialog", { name: "Save to Notebook" });
  fireEvent.click(await within(dialog).findByText("Biology"));
  const title = within(dialog).getAllByRole("textbox")[0] as HTMLInputElement;
  fireEvent.change(title, { target: { value: "My own title" } });
  await act(async () => {
    view.rerender(
      <SaveToNotebookModal
        open
        payload={{ ...payload }}
        messages={[...messages, { role: "user", content: "And Vmax?" }]}
        onClose={() => {}}
      />,
    );
  });
  expect(title.value).toBe("My own title");
  expect(
    (within(dialog).getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled,
  ).toBe(false);
});
