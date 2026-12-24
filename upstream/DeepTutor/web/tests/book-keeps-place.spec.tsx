import { act, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import BookPage from "@/app/(workspace)/learning/books/BooksRoute";
import { initI18n } from "@/i18n/init";
import { bookApi } from "@/lib/book-api";

initI18n("en");

// jsdom has none; the outline beside the chapter asks for one.
vi.stubGlobal("IntersectionObserver", class { observe() {} disconnect() {} });

const live = vi.hoisted(() => ({ event: (_event: { type: string }) => {} }));

vi.mock("next/navigation", () => ({
  useParams: () => ({ bookId: "bk", pageId: "pg" }),
  usePathname: () => "/learning/books/bk/pages/pg",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));
vi.mock("@/lib/use-book-stream", () => ({
  useBookStream: (_book: string, listen: (event: { type: string }) => void) => {
    live.event = listen;
  },
  bookEventKind: (event: { type: string }) => event.type,
  bookEventPageId: () => "",
}));
vi.mock("@/lib/book-api", () => ({
  BookApiError: class BookApiError extends Error {},
  bookApi: new Proxy({} as Record<string, unknown>, {
    get: (calls, name: string) => (calls[name] ??= vi.fn(() => Promise.resolve({ books: [], captures: [], progress }))),
  }),
}));

const progress = { bookmarked_page_ids: [], quiz_attempts: [], current_page_id: "pg", visited_page_ids: [] };
const page = (updated_at: number, text?: string) => ({
  id: "pg", book_id: "bk", chapter_id: "ch", title: "Chapter one", learning_objectives: [], content_type: "theory",
  status: "ready", order: 1, links: [], parent_page_id: "", error: "", created_at: 1, updated_at, block_count: 1,
  blocks: text
    ? [{ id: "b", type: "text", status: "ready", title: "", params: {}, payload: { content: text }, source_anchors: [], metadata: {}, error: "", created_at: 1, updated_at }]
    : [],
});
const summary = (status: string, updated_at: number) => ({
  book: { id: "bk", title: "Glycolysis", description: "", status, revision: updated_at, metadata: {}, language: "en", page_count: 1, chapter_count: 1, knowledge_bases: [], source: "own", can_edit: true, created_at: 1, updated_at },
  spine: null, pages: [page(updated_at)], progress, generation: null, inputs: null,
});

it("keeps the chapter on screen while the rest of the book is refreshed", async () => {
  const get = vi.mocked(bookApi.get as unknown as (id: string) => Promise<unknown>);
  const getPage = vi.mocked(bookApi.getPage as unknown as () => Promise<unknown>);
  get.mockResolvedValue(summary("compiling", 1));
  getPage.mockResolvedValue({ page: page(1, "The first text.") });
  render(<BookPage />);
  // The plain text stands there until the drawn one takes its place.
  await screen.findByText("The first text.");
  expect(screen.getByText("The first text.")).toBeInTheDocument();

  // Another chapter is finished: this one did not change and is not asked for again.
  getPage.mockClear();
  get.mockResolvedValue(summary("compiling", 1));
  // The page gathers such events for 300 ms before it asks for the book again.
  const refreshed = async () => {
    const before = get.mock.calls.length;
    await act(async () => {
      live.event({ type: "book_ready" });
      await vi.waitFor(() => expect(get.mock.calls.length).toBeGreaterThan(before));
    });
  };
  await refreshed();
  expect(screen.getByText("The first text.")).toBeInTheDocument();
  expect(getPage).not.toHaveBeenCalled();

  // This chapter changed: the old text stays until the new one is there.
  let arrive = (_page: unknown) => {};
  getPage.mockReturnValue(new Promise((done) => { arrive = done; }));
  get.mockResolvedValue(summary("ready", 2));
  await refreshed();
  expect(getPage).toHaveBeenCalledOnce();
  expect(screen.getByText("The first text.")).toBeInTheDocument();
  await act(async () => arrive({ page: page(2, "The corrected text.") }));
  expect(await screen.findByText("The corrected text.")).toBeInTheDocument();
  expect(screen.queryByText("The first text.")).toBeNull();
});
