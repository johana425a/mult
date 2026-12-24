import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AddMaterialsDialog, type PendingItem } from "@/components/reading/library/AddMaterialsDialog";
import { readingFailureMessage } from "@/lib/reading-failure";

const ADDRESS = "https://example.org/enzymes";
const mock = vi.hoisted(() => ({ importUrls: vi.fn(), create: vi.fn() }));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("i18next", () => ({
  default: { t: (key: string) => key, exists: () => false, language: "zh" },
}));
vi.mock("@/components/watching/WatchingBrowser", () => ({ WatchingBrowser: () => null }));
vi.mock("@/lib/reading-api", () => ({ uploadMaterial: vi.fn() }));
vi.mock("@/lib/reading-workspace-api", () => ({
  addReadingWorkspaceMaterial: vi.fn(),
  checkReadingDuplicates: vi.fn(async ({ urls }: { urls: string[] }) =>
    urls.map((url) => ({
      query: { filename: "", url },
      kind: "same_content",
      material: { material_id: "m1", title: "酶", source_kind: "web" },
      collections: [],
    })),
  ),
  createReadingWorkspace: mock.create,
  importReadingUrls: mock.importUrls,
  listReadingLibraryMaterials: vi.fn(),
  readingContentId: vi.fn(),
}));

function addAddress(before: PendingItem[] = []) {
  const onDone = vi.fn();
  render(<AddMaterialsDialog mode="create" onClose={vi.fn()} onDone={onDone} initialItems={before} />);
  const field = screen.getByPlaceholderText(/paste a link/);
  fireEvent.change(field, { target: { value: ADDRESS } });
  fireEvent.keyDown(field, { key: "Enter" });
  return onDone;
}

beforeEach(() => {
  vi.clearAllMocks();
  mock.create.mockResolvedValue({ workspace_id: "w1" });
  mock.importUrls.mockResolvedValue({ materials: [], workspace: { workspace_id: "w2" } });
});

describe("an address that is in the library already", () => {
  it("is used as it is, without reading the page again", async () => {
    const onDone = addAddress();
    await screen.findByText("Add a separate copy instead");
    fireEvent.click(screen.getByRole("button", { name: "Create and start reading" }));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(mock.create).toHaveBeenCalledWith(expect.objectContaining({ material_ids: ["m1"] }));
    expect(mock.importUrls).not.toHaveBeenCalled();
  });

  it("becomes a second material when the learner asks for one", async () => {
    const onDone = addAddress();
    fireEvent.click(await screen.findByText("Add a separate copy instead"));
    fireEvent.click(screen.getByRole("button", { name: "Create and start reading" }));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(mock.importUrls).toHaveBeenCalledWith(
      expect.objectContaining({ urls: [ADDRESS], reuse: false }),
    );
  });
});

describe("a new collection without a name of its own", () => {
  const create = async (onDone: ReturnType<typeof vi.fn>) => {
    fireEvent.click(screen.getByRole("button", { name: "Create and start reading" }));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
  };

  it("is called like the page, which nobody has read yet", async () => {
    const onDone = addAddress();
    fireEvent.click(await screen.findByText("Add a separate copy instead"));
    await create(onDone);
    expect(mock.importUrls.mock.lastCall![0].workspace_title).toBeUndefined();
  });

  it("is called like the page that the library has already", async () => {
    const onDone = addAddress();
    await screen.findByText("Add a separate copy instead");
    await create(onDone);
    expect(mock.create.mock.lastCall![0].title).toBe("酶");
  });

  it("has the whole title of the first material", async () => {
    const onDone = addAddress([{
      key: "library:m9", kind: "library", label: "3.2 酶的动力学", decision: "reuse",
      material: { material_id: "m9", title: "3.2 酶的动力学" } as PendingItem["material"],
    }]);
    await screen.findByText("Add a separate copy instead");
    await create(onDone);
    expect(mock.create.mock.lastCall![0].title).toBe("3.2 酶的动力学");
  });

  it("keeps the name that the learner gave it", async () => {
    const onDone = addAddress();
    fireEvent.change(screen.getByPlaceholderText(/taken from the first material/), { target: { value: "期末" } });
    fireEvent.click(await screen.findByText("Add a separate copy instead"));
    await create(onDone);
    expect(mock.importUrls.mock.lastCall![0].workspace_title).toBe("期末");
  });
});

it("says what stopped an import that nobody goes on with", () => {
  const t = ((key: string) => key) as never;
  expect(readingFailureMessage({ error_code: "import_interrupted" }, t)).toBe(
    "The app was closed before this was ready. Try again.",
  );
});
