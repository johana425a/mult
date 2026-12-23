import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import OfficeTextPreview from "@/components/chat/preview/previewers/OfficeTextPreview";

const fixture = vi.hoisted(() => ({ apiFetch: vi.fn() }));

vi.mock("@/lib/api", () => ({ apiFetch: fixture.apiFetch }));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const SENT = "/files/attachments/s1/a1/book.epub?dt_workspace=source-workspace";
const CUT = "Chapter one... (truncated, 300000 chars total)";

const answer = (text: string) => new Response(text, { status: 200 });

function show(props: Partial<Parameters<typeof OfficeTextPreview>[0]>) {
  return render(
    <OfficeTextPreview filename="book.epub" extractedText={undefined} url={SENT} {...props} />,
  );
}

const asked = () =>
  fixture.apiFetch.mock.calls.map(
    ([address, options]) =>
      [new URL(address, window.location.origin), options] as [URL, RequestInit],
  );

beforeEach(() => {
  window.history.replaceState({}, "", "/chat?dt_workspace=active-workspace");
  fixture.apiFetch.mockReset();
});

it("takes the text of a book that was just sent out of the file", async () => {
  fixture.apiFetch.mockResolvedValue(answer("The very last sentence."));
  show({});

  expect(await screen.findByText("The very last sentence.")).toBeInTheDocument();
  const [[address]] = asked();
  expect(address.pathname).toBe("/api/file-preview/text");
  expect(address.searchParams.get("source")).toBe(SENT);
  expect(address.searchParams.get("dt_workspace")).toBe("source-workspace");
});

it("sends a file that has no address yet", async () => {
  const picked = "data:application/epub+zip;base64,UEs=";
  fixture.apiFetch
    .mockResolvedValueOnce({ ok: true, blob: async () => new Blob(["PK"]) } as Response)
    .mockResolvedValueOnce(answer("Mitochondria."));
  show({ url: picked });

  expect(await screen.findByText("Mitochondria.")).toBeInTheDocument();
  const [address, options] = asked()[1];
  expect(address.pathname).toBe("/api/file-preview/text");
  expect(address.searchParams.has("source")).toBe(false);
  expect(options.method).toBe("POST");
  expect(((options.body as FormData).get("file") as File).name).toBe("book.epub");
});

it("shows a long book to its end, though the message keeps only its beginning", async () => {
  fixture.apiFetch.mockResolvedValue(answer("Chapter one and the last chapter."));
  show({ extractedText: CUT });

  expect(await screen.findByText("Chapter one and the last chapter.")).toBeInTheDocument();
});

it("shows what the message keeps when the file cannot be read any more", async () => {
  fixture.apiFetch.mockResolvedValue(new Response("", { status: 404 }));
  show({ extractedText: CUT });

  expect(await screen.findByText(CUT)).toBeInTheDocument();
  expect(screen.queryByText("Preview is not available for this file type.")).toBeNull();
});

it("asks for nothing when the whole text is there", () => {
  show({ extractedText: "All of it." });

  expect(screen.getByText("All of it.")).toBeInTheDocument();
  expect(fixture.apiFetch).not.toHaveBeenCalled();
});

it("reads a document of a knowledge base from the address that belongs to it", async () => {
  fixture.apiFetch.mockResolvedValue(answer("From the base."));
  const extractedTextUrl = "/api/knowledge-bases/bio/file-preview-text/book.epub";
  show({ extractedTextUrl });

  expect(await screen.findByText("From the base.")).toBeInTheDocument();
  expect(asked()[0][0].pathname).toBe(extractedTextUrl);
});

it("opens a book at a chapter, not at the list that names it", async () => {
  const seen: string[] = [];
  Element.prototype.scrollIntoView = function () {
    seen.push(this.textContent ?? "");
  };
  const text = "Contents\nChapter 1\nChapter 2\nChapter 1\nCells.\nChapter 2\nEnergy, see Chapter 2.";
  fixture.apiFetch.mockImplementation(async () => answer(text));
  const { container, rerender } = show({ heading: "Chapter 2" });

  await waitFor(() => expect(container.querySelector("pre")).toHaveTextContent("Contents"));
  expect(container.querySelector("pre")).toHaveTextContent(text, { normalizeWhitespace: false });
  expect(seen).toEqual(["Chapter 2\nEnergy, see Chapter 2."]);

  rerender(
    <OfficeTextPreview filename="b.epub" extractedText={text} url={SENT} heading="Chapter 9" />,
  );
  expect(container.querySelector("pre")).toHaveTextContent("Contents");
  expect(seen).toHaveLength(1);
});

it("offers the download of a file without a text", async () => {
  fixture.apiFetch.mockResolvedValue(new Response("", { status: 422 }));
  show({});

  expect(
    await screen.findByText("Preview is not available for this file type."),
  ).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Download" })).toHaveAttribute("href", SENT);
});
