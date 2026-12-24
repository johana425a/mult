import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { expect, it, vi } from "vitest";

const doc = (id: string) => ({
  material_id: id, title: id, filename: `${id}.txt`, render_mode: "text", unit: "section", unit_count: 9,
  unit_refs: [], outline: [], has_raw_view: false, revision: 1, notes: [], content_format: "plain",
});
const position = vi.hoisted(() => vi.fn(async () => ({ locator: 7 })));
vi.mock("@/lib/reading-api", async (original) => ({
  ...(await original<typeof import("@/lib/reading-api")>()),
  getMaterial: vi.fn(async (id: string) => doc(id)),
  listAnnotations: vi.fn(async () => []),
  getReadingPosition: position,
  saveReadingPosition: vi.fn(async () => ({})),
}));
vi.mock("@/components/reading/ReadingExtensionBar", () => ({ ReadingExtensionBar: () => null }));
vi.mock("@/components/reading/TextUnitView", () => ({
  unitLabel: () => "section",
  TextUnitView: ({ materialId, jump }: { materialId: string; jump: { locator: number } | null }) => (
    <p data-testid="view">{`${materialId} ${jump?.locator ?? "start"}`}</p>
  ),
}));

import { ReaderPane } from "@/components/reading/ReaderPane";
import { ReadingProvider, useReading } from "@/context/ReadingContext";
import { initI18n } from "@/i18n/init";
import { getMaterial } from "@/lib/reading-api";

initI18n("en");

function Reader() {
  const { openMaterial } = useReading();
  useEffect(() => void openMaterial("aaaaaaaa"), [openMaterial]);
  return (
    <>
      <ReaderPane sessionId="s1" onClose={() => {}} />
      <a href="#dt-material-bbbbbbbb-locator-3">page 3 of the other document</a>
      <a href="#dt-material-aaaaaaaa-revision-1-locator-2">削除した資料の引用</a>
    </>
  );
}

it("opens another document at the cited page, not where it was last left", async () => {
  render(<ReadingProvider><Reader /></ReadingProvider>);
  // A document that is simply opened goes on where the reader left it.
  await waitFor(() => expect(screen.getByTestId("view")).toHaveTextContent("aaaaaaaa 7"));
  fireEvent.click(screen.getByText("page 3 of the other document"));
  await waitFor(() => expect(screen.getByTestId("view")).toHaveTextContent("bbbbbbbb 3"));
  await act(async () => void (await new Promise((resolve) => setTimeout(resolve, 50))));
  expect(screen.getByTestId("view")).toHaveTextContent("bbbbbbbb 3");

  // 元の資料を削除した後。実際の読書 API に 404 を渡し、別の作業スペースを探さない。
  const api = await vi.importActual<typeof import("@/lib/reading-api")>("@/lib/reading-api");
  vi.mocked(getMaterial).mockImplementationOnce(api.getMaterial);
  const request = vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(JSON.stringify({ detail: "not found" }), { status: 404 }),
  );
  try {
    fireEvent.click(screen.getByText("削除した資料の引用"));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This citation no longer opens its source. Check the workspace or import the document again.",
    );
    expect(request).toHaveBeenCalledTimes(1);
    const url = new URL(String(request.mock.calls[0][0]), window.location.href);
    expect(url.pathname).toBe("/api/reading/materials/aaaaaaaa");
    expect(url.searchParams.get("dt_workspace")).toBe("");
    expect(screen.getByTestId("view")).toHaveTextContent("bbbbbbbb 3");
    fireEvent.click(screen.getByText("page 3 of the other document"));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(screen.getByTestId("view")).toHaveTextContent("bbbbbbbb 3");
  } finally {
    request.mockRestore();
  }
});
