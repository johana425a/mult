import type { CoWriterDocument, CoWriterUpdateOptions } from "@/lib/co-writer-api";

export interface ChatMarkdownNoteInput {
  title: string;
  content: string;
}

export interface SavedChatMarkdownNote {
  id: string;
  title: string;
  content: string;
}

export interface ChatMarkdownNoteDraft {
  title: string;
  content: string;
  saved: SavedChatMarkdownNote | null;
}

export const EMPTY_CHAT_MARKDOWN_NOTE_DRAFT: ChatMarkdownNoteDraft = {
  title: "",
  content: "",
  saved: null,
};

const CHAT_MARKDOWN_NOTE_KEY_PREFIX = "dt:chat-markdown-note:";

type ChatMarkdownNoteStorage = Pick<
  Storage,
  "getItem" | "setItem" | "removeItem"
>;

function storageKey(ownerId: string, sessionId: string | null): string {
  const owner = encodeURIComponent(ownerId);
  const session = sessionId ? encodeURIComponent(sessionId) : "pending";
  return `${CHAT_MARKDOWN_NOTE_KEY_PREFIX}${owner}:${session}`;
}

function parseDraft(raw: string | null): ChatMarkdownNoteDraft | null {
  if (!raw) return null;
  try {
    const value = JSON.parse(raw) as Partial<ChatMarkdownNoteDraft>;
    if (
      typeof value.title !== "string" ||
      typeof value.content !== "string" ||
      (value.saved !== null &&
        (typeof value.saved !== "object" ||
          typeof value.saved?.id !== "string" ||
          typeof value.saved.title !== "string" ||
          typeof value.saved.content !== "string"))
    ) {
      return null;
    }
    return {
      title: value.title,
      content: value.content,
      saved: value.saved
        ? {
            id: value.saved.id,
            title: value.saved.title,
            content: value.saved.content,
          }
        : null,
    };
  } catch {
    return null;
  }
}

/** Read only the old exact key. Do not claim or remove an unscoped pending note. */
export function oldChatMarkdownNote(
  ownerId: string,
  sessionId: string | null,
): ChatMarkdownNoteDraft | null {
  try {
    return parseDraft(window.localStorage.getItem(storageKey(ownerId, sessionId)));
  } catch {
    return null;
  }
}

export function loadChatMarkdownNoteDraft(
  ownerId: string,
  sessionId: string | null,
  storage: ChatMarkdownNoteStorage | null = typeof window === "undefined"
    ? null
    : window.localStorage,
): ChatMarkdownNoteDraft {
  if (!storage) return EMPTY_CHAT_MARKDOWN_NOTE_DRAFT;

  const key = storageKey(ownerId, sessionId);
  const draft = parseDraft(storage.getItem(key));
  if (!sessionId) return draft ?? EMPTY_CHAT_MARKDOWN_NOTE_DRAFT;

  // A note started before a new chat receives its session id is adopted by
  // that session instead of leaking into the next new chat.
  const pending = parseDraft(storage.getItem(storageKey(ownerId, null)));
  if (!draft && pending) {
    try {
      storage.setItem(key, JSON.stringify(pending));
      storage.removeItem(storageKey(ownerId, null));
    } catch {
      // If adoption cannot be persisted, return the pending draft so this
      // session still gets the content in memory.
    }
    return pending;
  }
  return draft ?? EMPTY_CHAT_MARKDOWN_NOTE_DRAFT;
}

export function saveChatMarkdownNoteDraft(
  ownerId: string,
  sessionId: string | null,
  draft: ChatMarkdownNoteDraft,
  storage: ChatMarkdownNoteStorage | null = typeof window === "undefined"
    ? null
    : window.localStorage,
): void {
  if (!storage) return;
  try {
    storage.setItem(storageKey(ownerId, sessionId), JSON.stringify(draft));
  } catch {
    // Storage can be unavailable or full. The in-memory draft remains usable.
  }
}

export interface ChatMarkdownNoteStore {
  /** null when it was deleted. The writing page changes and deletes it, too. */
  get(docId: string, workspaceId?: string): Promise<CoWriterDocument | null>;
  create(
    payload: { title?: string | null; content?: string },
    workspaceId?: string,
  ): Promise<CoWriterDocument>;
  update(
    docId: string,
    payload: { title?: string | null; content?: string | null },
    options?: CoWriterUpdateOptions,
  ): Promise<CoWriterDocument>;
}

export function isChatMarkdownNoteDirty(
  input: ChatMarkdownNoteInput,
  saved: SavedChatMarkdownNote | null,
): boolean {
  const title = input.title.trim();
  if (!saved) return Boolean(title || input.content.trim());
  return title !== saved.title.trim() || input.content !== saved.content;
}

function savedNote(document: CoWriterDocument): SavedChatMarkdownNote {
  return {
    id: document.id,
    title: document.title,
    content: document.content ?? "",
  };
}

/** Shows what the writing page made of the note, unless the learner has text here that is not saved. */
export function adoptStoredNote(
  draft: ChatMarkdownNoteDraft,
  document: CoWriterDocument | null,
): ChatMarkdownNoteDraft {
  if (!document) return { ...draft, saved: null };
  if (isChatMarkdownNoteDirty(draft, draft.saved)) return draft;
  const saved = savedNote(document);
  return { title: saved.title, content: saved.content, saved };
}

/** A note that was changed on the writing page meanwhile, or deleted there, is not overwritten: this text becomes a new one. */
export async function persistChatMarkdownNote(
  input: ChatMarkdownNoteInput,
  saved: SavedChatMarkdownNote | null,
  store: ChatMarkdownNoteStore,
  workspaceId?: string,
): Promise<SavedChatMarkdownNote> {
  const title = input.title.trim();
  const payload = { title: title || null, content: input.content };
  const stored = saved && (await store.get(saved.id, workspaceId));
  if (
    !stored ||
    (stored.content ?? "") !== saved.content ||
    (title !== saved.title.trim() && stored.title !== saved.title && title !== stored.title)
  ) {
    return savedNote(await store.create(payload, workspaceId));
  }
  // A title that was not touched here keeps the name it was given there.
  if (title === saved.title.trim()) payload.title = null;
  // Also cover the interval between this read and the actual write.
  return savedNote(await store.update(stored.id, payload, {
    workspaceId,
    expectedRevision: stored.revision,
    conflictTitle: title || stored.title,
  }));
}

export function reconcileChatMarkdownNoteAfterSave(
  latest: ChatMarkdownNoteInput,
  request: ChatMarkdownNoteInput,
  saved: SavedChatMarkdownNote,
): ChatMarkdownNoteInput {
  return {
    title: latest.title === request.title ? saved.title : latest.title,
    content:
      latest.content === request.content ? saved.content : latest.content,
  };
}
