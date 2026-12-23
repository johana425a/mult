import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import BookPage from "@/app/(workspace)/learning/books/BooksRoute";
import { initI18n } from "@/i18n/init";
import { BookApiError, bookApi } from "@/lib/book-api";
import { notify } from "@/lib/notifications";

initI18n("en");

vi.mock("next/navigation", () => ({
  useParams: () => ({ bookId: "bk" }),
  usePathname: () => "/learning/books/bk",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));
const live = vi.hoisted(() => ({ event: (_event: { type: string }) => {} }));
vi.mock("@/lib/use-book-stream", () => ({
  useBookStream: (_book: string, listen: (event: { type: string }) => void) => {
    live.event = listen;
  },
  bookEventKind: (event: { type: string }) => event.type,
  bookEventPageId: () => "",
}));
vi.mock("@/lib/notifications", () => ({ notify: vi.fn() }));
vi.mock("@/lib/learning-library", () => ({
  learningLibrary: () => Promise.resolve({ items: [], can_create: true, unavailable_workspaces: [] }),
}));
vi.mock("@/lib/book-api", async (original) => ({
  ...(await original<object>()),
  bookApi: new Proxy({} as Record<string, unknown>, {
    get: (calls, name: string) => (calls[name] ??= vi.fn(() => Promise.resolve({ captures: [], progress }))),
  }),
}));

// The two editors keep their own words; here only what they hand over counts.
vi.mock("@/app/(workspace)/learning/books/components/BookCreator", () => ({
  default: (props: { onConfirmProposal: (proposal: object) => void; confirmLoading: boolean }) => (
    <button disabled={props.confirmLoading} onClick={() => props.onConfirmProposal({ title: "Mine" })}>
      Confirm proposal
    </button>
  ),
}));
vi.mock("@/app/(workspace)/learning/books/components/SpineEditor", () => ({
  default: (props: { onConfirm: (spine: object, all: boolean, types: null) => void; loading: boolean }) => (
    <button disabled={props.loading} onClick={() => props.onConfirm({ chapters: [] }, true, null)}>
      Confirm outline
    </button>
  ),
}));
vi.mock("@/app/(workspace)/learning/books/components/PageReader", () => ({ default: () => <p>The reader</p> }));
vi.mock("@/app/(workspace)/learning/books/components/BookModelControl", () => ({ BookModelControl: () => null }));
vi.mock("@/app/(workspace)/learning/books/components/BookChatPanel", () => ({ default: () => null }));

const EMPTY_ACCOUNT = "The selected provider reports a usage limit for this account. Check that account quota.";
const progress = { bookmarked_page_ids: [], quiz_attempts: [], current_page_id: "", visited_page_ids: [] };
const book = (status: string, revision: number) => ({
  book: {
    id: "bk", title: "Enzymes", description: "", status, revision, metadata: {}, language: "en", page_count: 0,
    chapter_count: 0, knowledge_bases: [], source: "own", can_edit: true, created_at: 1, updated_at: revision,
    proposal: { title: "Enzymes" },
  },
  spine: status === "draft" ? null : { book_id: "bk", version: 1, chapters: [] },
  pages: [], progress, generation: null, inputs: null,
});
const calls = bookApi as unknown as Record<"get" | "confirmProposal" | "confirmSpine", ReturnType<typeof vi.fn>>;
const refusal = (code: string, status: number, detail: string) => new BookApiError(detail, status, code);

describe("a step of a new book that fails", () => {
  beforeEach(() => {
    vi.mocked(notify).mockClear();
    vi.spyOn(console, "error").mockImplementation(() => {});
    for (const call of [calls.get, calls.confirmProposal, calls.confirmSpine]) call.mockReset();
  });

  it("says why the outline was not written, and writes it when the account is paid", async () => {
    calls.get.mockResolvedValue(book("draft", 4));
    calls.confirmProposal.mockRejectedValueOnce(refusal("model_rate_or_quota_limit", 502, EMPTY_ACCOUNT));
    render(<BookPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Confirm proposal" }));
    await waitFor(() =>
      expect(notify).toHaveBeenCalledWith(expect.stringContaining("no quota or balance left"), expect.anything()),
    );

    calls.confirmProposal.mockResolvedValueOnce({ ...book("spine_ready", 5), book_revision: 5 });
    calls.get.mockResolvedValue(book("spine_ready", 5));
    const confirm = screen.getByRole("button", { name: "Confirm proposal" });
    await waitFor(() => expect(confirm).toBeEnabled());
    fireEvent.click(confirm);
    expect(await screen.findByRole("button", { name: "Confirm outline" })).toBeInTheDocument();
    expect(calls.confirmProposal.mock.calls.map(([, , revision]) => revision)).toEqual([4, 4]);
    expect(notify).toHaveBeenCalledOnce();
  });

  it("takes the step again by itself when only its own number was old", async () => {
    calls.get.mockResolvedValue(book("draft", 4));
    calls.confirmProposal
      .mockRejectedValueOnce(refusal("book_revision_conflict", 409, "This book changed."))
      .mockResolvedValueOnce({ ...book("spine_ready", 8), book_revision: 8 });
    render(<BookPage />);
    const confirm = await screen.findByRole("button", { name: "Confirm proposal" });
    calls.get.mockResolvedValueOnce(book("draft", 7)).mockResolvedValue(book("spine_ready", 8));
    fireEvent.click(confirm);
    expect(await screen.findByRole("button", { name: "Confirm outline" })).toBeInTheDocument();
    expect(calls.confirmProposal.mock.calls.map(([, , revision]) => revision)).toEqual([4, 7]);
    expect(notify).not.toHaveBeenCalled();
  });

  it("shows an outline that came after its request was cut off", async () => {
    calls.get.mockResolvedValue(book("draft", 4));
    calls.confirmProposal.mockRejectedValueOnce(new Error("Book WebSocket connection failed"));
    render(<BookPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Confirm proposal" }));
    await waitFor(() => expect(notify).toHaveBeenCalledOnce());
    expect(vi.mocked(notify).mock.calls[0][0]).not.toContain("WebSocket");

    calls.get.mockResolvedValue(book("spine_ready", 5));
    act(() => live.event({ type: "spine_ready" }));
    expect(await screen.findByRole("button", { name: "Confirm outline" })).toBeInTheDocument();
  });

  it("says why an outline was not taken, and keeps it on screen", async () => {
    calls.get.mockResolvedValue(book("spine_ready", 5));
    calls.confirmSpine.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    render(<BookPage />);
    const confirm = await screen.findByRole("button", { name: "Confirm outline" });
    fireEvent.click(confirm);
    await waitFor(() => expect(notify).toHaveBeenCalledOnce());
    expect(vi.mocked(notify).mock.calls[0][0]).not.toContain("fetch");
    await waitFor(() => expect(confirm).toBeEnabled());

    calls.confirmSpine.mockResolvedValueOnce({ pages: [], book_revision: 6 });
    calls.get.mockResolvedValue(book("compiling", 6));
    fireEvent.click(confirm);
    expect(await screen.findByText("The reader")).toBeInTheDocument();
  });
});
