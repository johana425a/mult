import { useRef, useState } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { ComposerInputHandle } from "@/components/chat/home/ComposerInput";
import { useDraftChoices } from "@/features/chat/controllers/useDraftChoices";
import { useComposerDraft } from "@/hooks/useComposerDraft";
import { heldDrafts, isEmptyDraft, type WorkspaceDraft } from "@/lib/workspace-drafts";

const stored = vi.hoisted(() => new Map<string, unknown>());
vi.mock("@/lib/workspace-drafts", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/workspace-drafts")>();
  return {
    ...real,
    readWorkspaceDraft: async (_workspace: string, path: string) => stored.get(path),
    saveWorkspaceDraft: async (draft: WorkspaceDraft, _workspace: string, path: string) => {
      if (real.isEmptyDraft(draft)) stored.delete(path);
      else stored.set(path, structuredClone(draft));
    },
  };
});

beforeEach(() => {
  vi.useFakeTimers();
  stored.clear();
  heldDrafts.clear();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

/** A chat page: a box, a model for a new chat, books and whether they stay. */
function Page({ conversation = null, address = null }: { conversation?: string | null; address?: string | null }) {
  const textarea = useRef<HTMLTextAreaElement>(null);
  const input = useRef<ComposerInputHandle>({
    getValue: () => textarea.current?.value ?? "",
    setValue: (text: string) => { if (textarea.current) textarea.current.value = text; },
    clear: () => { if (textarea.current) textarea.current.value = ""; },
  } as ComposerInputHandle);
  const [model, setModel] = useState<string | null>(address);
  const [books, setBooks] = useState<string[]>([]);
  const [everyTurn, setEveryTurn] = useState<{ books: boolean } | undefined>();
  const { draftChoices, restoreDraftChoices } = useDraftChoices(
    { books: [books, setBooks], everyTurn: [everyTurn, setEveryTurn] },
    conversation ? null : { model: [model, setModel] },
  );
  const { draftChanged, draftSent } = useComposerDraft({
    conversationId: conversation,
    inputHandleRef: input,
    textareaRef: textarea,
    attachments: NO_FILES,
    onAddFiles: () => {},
    choices: draftChoices,
    onRestoreChoices: restoreDraftChoices,
  });
  return (
    <>
      <textarea ref={textarea} onChange={draftChanged} />
      <button onClick={() => setModel("reads pictures")}>model</button>
      <button onClick={() => setBooks(["Cells"])}>books</button>
      <button onClick={() => setEveryTurn({ books: true })}>every turn</button>
      <button
        onClick={() => {
          input.current.clear();
          draftSent();
          if (!everyTurn?.books) setBooks([]);
        }}
      >
        send
      </button>
      <output>{`${model ?? "default"} | ${books.join()} | ${everyTurn?.books ? "every turn" : "once"}`}</output>
    </>
  );
}
const NO_FILES: WorkspaceDraft["attachments"] = [];

const settle = () => act(() => vi.advanceTimersByTimeAsync(1000));
const press = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
const type = (text: string) => fireEvent.change(screen.getByRole("textbox"), { target: { value: text } });
const chosen = () => screen.getByRole("status").textContent;
async function open(conversation: string | null = null, address: string | null = null) {
  cleanup();
  render(<Page conversation={conversation} address={address} />);
  await settle();
}

it("brings the model and the material back with the text of a new chat", async () => {
  await open();
  press("model");
  press("books");
  type("What is in this pic");
  await settle();

  await open();
  expect(screen.getByRole("textbox")).toHaveValue("What is in this pic");
  expect(chosen()).toBe("reads pictures | Cells | once");
});

it("starts a new chat with the defaults when nothing was written for it", async () => {
  await open();
  press("model");
  await settle();
  await open();
  expect(chosen()).toBe("default |  | once");
  expect(stored.size).toBe(0);
});

it("keeps the material of an unsent message without a text, but not after it was sent", async () => {
  await open("c1");
  press("books");
  await settle();
  await open("c2");
  expect(chosen()).toBe("default |  | once");
  await open("c1");
  expect(chosen()).toBe("default | Cells | once");

  press("send");
  await settle();
  await open("c1");
  expect(chosen()).toBe("default |  | once");
  expect(stored.size).toBe(0);
});

it("keeps sending the material of every turn after the first message replaced the page", async () => {
  const view = render(<Page />);
  await settle();
  press("books");
  press("every turn");
  type("First");
  press("send");
  // The chat gets its conversation, and at once its address the page of it.
  view.rerender(<Page conversation="c1" />);
  await open("c1");
  expect(chosen()).toBe("default | Cells | every turn");
  // Also after a reload, when only the database knows.
  heldDrafts.clear();
  await open("c1");
  expect(chosen()).toBe("default | Cells | every turn");
  await open();
  expect(chosen()).toBe("default |  | once");
});

it("does not replace what was chosen since, or what the address asks for", async () => {
  await open();
  press("model");
  type("Half a question");
  await settle();
  await open(null, "from the address");
  expect(chosen()).toBe("from the address |  | once");
  expect(screen.getByRole("textbox")).toHaveValue("Half a question");
});

it("takes settings alone for an empty message", () => {
  const nothing = { text: "", attachments: [] };
  expect(isEmptyDraft({ ...nothing, choices: { setup: { model: "x" } } })).toBe(true);
  expect(isEmptyDraft({ ...nothing, choices: { material: { books: ["x"] } } })).toBe(false);
});
