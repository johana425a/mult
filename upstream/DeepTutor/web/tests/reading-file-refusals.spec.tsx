import React from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AddMaterialsDialog } from "@/components/reading/library/AddMaterialsDialog";
import {
  ReadingImportError,
  readingActionError,
  readingImportError,
  readingViewNotes,
} from "@/lib/reading-notes";

const mock = vi.hoisted(() => ({ upload: vi.fn(), create: vi.fn() }));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("i18next", () => ({
  default: { t: (key: string) => key, exists: () => false, language: "zh" },
}));
vi.mock("@/components/watching/WatchingBrowser", () => ({ WatchingBrowser: () => null }));
vi.mock("@/lib/reading-api", () => ({ uploadMaterial: mock.upload }));
vi.mock("@/lib/reading-workspace-api", () => ({
  addReadingWorkspaceMaterial: vi.fn(),
  checkReadingDuplicates: vi.fn().mockResolvedValue([]),
  createReadingWorkspace: mock.create,
  importReadingUrls: vi.fn(),
  listReadingLibraryMaterials: vi.fn(),
  readingContentId: vi.fn().mockResolvedValue("0123456789abcdef"),
}));

const uploadedNames = () => mock.upload.mock.calls.map(([file]) => (file as File).name);

function choose(mode: "create" | "upload", ...names: string[]) {
  const onDone = vi.fn();
  const onClose = vi.fn();
  const { container } = render(
    <AddMaterialsDialog mode={mode} onClose={onClose} onDone={onDone} />,
  );
  fireEvent.change(container.querySelector('input[type="file"]')!, {
    target: { files: names.map((name) => new File(["x"], name)) },
  });
  return { onDone, onClose };
}

beforeEach(() => {
  vi.clearAllMocks();
  mock.create.mockResolvedValue({ workspace_id: "w1" });
  mock.upload.mockImplementation(async (file: File) => {
    if (file.name.endsWith(".doc")) throw new ReadingImportError("old_office");
    return { material_id: `id-${file.name}` };
  });
});

describe("a file that cannot be read", () => {
  it("says why on its own row and does not cost the learner the other files", async () => {
    const { onDone } = choose("create", "旧.doc", "讲义.docx");
    fireEvent.click(screen.getByRole("button", { name: "Create and start reading" }));

    const reason = await screen.findByRole("alert");
    expect(reason).toHaveTextContent(/Save it as \.docx/);
    expect(within(reason.closest("li")!).getByText("旧.doc")).toBeInTheDocument();
    expect(uploadedNames()).toEqual(["旧.doc", "讲义.docx"]);
    expect(onDone).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Create and start reading" }));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(uploadedNames()).toHaveLength(2);
    expect(mock.create).toHaveBeenCalledWith({ title: "讲义", material_ids: ["id-讲义.docx"] });
  });

  it("leaves nothing to press when every file was refused", async () => {
    choose("create", "旧.doc");
    const button = screen.getByRole("button", { name: "Create and start reading" });
    fireEvent.click(button);
    expect(await screen.findByText("None of these files can be added.")).toBeInTheDocument();
    expect(button).toBeDisabled();
  });

  it("sends a file again after a failure that is not the file's own", async () => {
    mock.upload.mockRejectedValueOnce(new Error("Failed to fetch"));
    const { onDone } = choose("create", "讲义.docx");
    const button = screen.getByRole("button", { name: "Create and start reading" });
    fireEvent.click(button);
    expect(await screen.findByText("Press the button again to retry.")).toBeInTheDocument();
    expect(screen.queryByText(/Failed to fetch/)).toBeNull();
    fireEvent.click(button);
    await waitFor(() => expect(onDone).toHaveBeenCalled());
  });

  it("shows the files that did arrive when an upload is closed half way", async () => {
    const { onDone, onClose } = choose("upload", "旧.doc", "讲义.docx");
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    await screen.findByRole("alert");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onDone).toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("codes from the server", () => {
  it("translates the reasons it knows and leaves everything else alone", () => {
    const refused = readingImportError({ code: "reading_import_failed", reason: "locked" });
    expect(refused?.message).toMatch(/password/);
    expect(readingImportError({ code: "reading_import_failed", reason: "toString" })).toBeNull();
    expect(readingImportError({ code: "reading_storage_busy", message: "x" })).toBeNull();
    expect(readingImportError("text")).toBeNull();
  });

  it("says why an action on a page stopped", () => {
    expect(readingActionError({ code: "reading_page_without_text" })?.message).toMatch(/no text/);
    expect(readingActionError({ code: "reading_action_model", reason: "401" })?.message).not.toMatch(/401/);
    expect(readingActionError({ code: "valueOf" })).toBeNull();
    expect(readingActionError("text")).toBeNull();
  });

  it("skips notes it does not know", () => {
    expect(readingViewNotes(["sheet_values", "later"])).toHaveLength(1);
    expect(readingViewNotes(undefined)).toEqual([]);
  });
});
