// DeepSteam: a note of a chat is a document of the writing page. Whoever saved last once wiped what the other had written.
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import ChatMarkdownNoteTab from "@/components/chat/home/ChatMarkdownNoteTab";
import CoWriterWorkspace from "@/features/co-writer/components/CoWriterWorkspace";

type Stored = { id: string; title: string; content: string; created_at: number; updated_at: number };
const server = vi.hoisted(() => ({ documents: new Map<string, unknown>(), clock: 0, down: false }));

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));
vi.mock("@/hooks/useAuthStatus", () => ({
  useAuthStatus: () => ({ loading: false, statusAvailable: true, enabled: false }),
}));
vi.mock("@/hooks/useLLMOptions", () => ({
  useLLMOptions: () => ({ options: [], activeDefault: null, loading: false, error: false, refresh: vi.fn() }),
}));
vi.mock("@/lib/api", () => ({ apiUrl: (path: string) => path, apiFetch: vi.fn() }));
vi.mock("@/components/common/MarkdownRenderer", () => ({ default: () => null }));
vi.mock("@/features/knowledge/api/catalog", () => ({ listKnowledgeBases: vi.fn().mockResolvedValue([]) }));
vi.mock("@/lib/co-writer-api", () => {
  // The clock of the server is the clock of this computer.
  const now = () => (server.clock = Math.max(server.clock + 0.001, Date.now() / 1000));
  const answer = async <T,>(work: () => T): Promise<T> => {
    if (server.down) throw new Error("Request failed (503): away");
    return work();
  };
  const found = (id: string) => {
    if (!server.documents.has(id)) throw new Error("Request failed (404): Document not found");
    return server.documents.get(id) as Stored;
  };
  return {
    exportCoWriterDocx: vi.fn(),
    getCoWriterDocument: (id: string) => answer(() => ({ ...found(id) })),
    createCoWriterDocument: (payload: Partial<Stored>) =>
      answer(() => {
        const document = { id: `note-${server.documents.size + 1}`, title: payload.title ?? "", content: payload.content ?? "", created_at: now(), updated_at: now() };
        server.documents.set(document.id, document);
        return { ...document };
      }),
    updateCoWriterDocument: (id: string, payload: Partial<Stored>) =>
      answer(() => {
        const document = { ...found(id), updated_at: now() };
        if (payload.title != null) document.title = payload.title;
        if (payload.content != null) document.content = payload.content;
        server.documents.set(id, document);
        return { ...document };
      }),
  };
});

const texts = () => [...(server.documents.values() as Iterable<Stored>)].map((document) => document.content);
const stored = (id: string) => (server.documents.get(id) as Stored).content;

async function inChat(text?: string): Promise<HTMLTextAreaElement> {
  cleanup();
  render(<ChatMarkdownNoteTab sessionId="chat-1" />);
  await act(async () => {});
  const box = screen.getByRole<HTMLTextAreaElement>("textbox", { name: "Markdown" });
  if (text !== undefined) {
    fireEvent.change(box, { target: { value: text } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await act(async () => {});
  }
  return box;
}

async function inWriting(id: string, text?: string): Promise<HTMLTextAreaElement> {
  cleanup();
  await act(async () => {});
  render(<CoWriterWorkspace docId={id} />);
  const box = await waitFor(() => {
    const editor = document.querySelector<HTMLTextAreaElement>("textarea[spellcheck]");
    if (!editor) throw new Error("no editor");
    return editor;
  });
  await act(async () => {});
  if (text !== undefined) fireEvent.change(box, { target: { value: text } });
  return box;
}

beforeEach(() => {
  window.localStorage.clear();
  server.documents.clear();
  server.down = false;
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
});
afterEach(() => vi.unstubAllGlobals());

it("what was written on the writing page is there when the learner comes back to the chat", async () => {
  await inChat("One line.");
  await inWriting("note-1", "One line. And a whole page.");
  expect(await inChat()).toHaveValue("One line. And a whole page.");
  await inChat("One line. And a whole page. The end.");
  expect(texts()).toEqual(["One line. And a whole page. The end."]);
});

it("what was written in the chat is not replaced by what the writing page had shown before", async () => {
  await inChat("One line.");
  await inWriting("note-1");
  await inChat("One line. Another in the chat.");
  expect(await inWriting("note-1")).toHaveValue("One line. Another in the chat.");
  cleanup();
  await act(async () => {});
  expect(texts()).toEqual(["One line. Another in the chat."]);
});

it("a text that could not be saved comes back, and stands beside a newer one", async () => {
  await inChat("One line.");
  await inWriting("note-1", "One line. Not saved.");
  server.down = true;
  cleanup();
  await act(async () => {});
  server.down = false;
  expect(await inWriting("note-1")).toHaveValue("One line. Not saved.");

  server.down = true;
  cleanup();
  await act(async () => {});
  server.down = false;
  await new Promise((done) => setTimeout(done, 5));
  await inChat("One line. From the chat.");
  expect(await inWriting("note-1")).toHaveValue("One line. From the chat.");
  expect(texts()).toEqual(["One line. From the chat.", "One line. Not saved."]);
});

it("both texts are kept when the note was changed in both places", async () => {
  await inChat("One line.");
  const box = await inChat();
  server.documents.set("note-1", { ...(server.documents.get("note-1") as Stored), content: "Changed there." });
  fireEvent.change(box, { target: { value: "Changed here." } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await act(async () => {});
  expect(texts()).toEqual(["Changed there.", "Changed here."]);
  expect(screen.getByRole("status")).toHaveTextContent("saved as a note of its own");
});

it("a name given on the writing page stays when the text goes on in the chat", async () => {
  await inChat("One line.");
  const box = await inChat();
  server.documents.set("note-1", { ...(server.documents.get("note-1") as Stored), title: "Osmosis" });
  fireEvent.change(box, { target: { value: "One line. More." } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await act(async () => {});
  expect([...server.documents.values()]).toMatchObject([{ title: "Osmosis", content: "One line. More." }]);
});

it("a note whose document was deleted can be saved again", async () => {
  await inChat("One line.");
  server.documents.clear();
  await inChat("One line. More.");
  expect(texts()).toEqual(["One line. More."]);
});

it("a document that could not be read offers no empty page to write on", async () => {
  await inChat("One line.");
  server.down = true;
  cleanup();
  render(<CoWriterWorkspace docId="note-1" />);
  const retry = await screen.findByRole("button", { name: "Try again" });
  expect(document.querySelector("textarea")).toBeNull();
  server.down = false;
  fireEvent.click(retry);
  await waitFor(() => expect(document.querySelector("textarea[spellcheck]")).toHaveValue("One line."));
  expect(stored("note-1")).toBe("One line.");
});
