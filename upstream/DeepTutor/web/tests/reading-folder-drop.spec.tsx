import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { ReadingFolderPage } from "@/components/reading/library/ReadingFolder";
import { initI18n } from "@/i18n/init";

initI18n("en");
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }));
vi.mock("@/hooks/useChatWorkspaces", () => ({ useChatWorkspaces: () => ({ workspaces: [], error: "" }) }));
vi.mock("@/lib/reading-workspace-api", async (original) => ({
  ...(await original<typeof import("@/lib/reading-workspace-api")>()),
  getReadingWorkspace: async () => ({ workspace: { workspace_id: "w1", title: "Enzymes", tabs: [] }, sessions: [] }),
  readingContentId: async () => "c1",
  checkReadingDuplicates: async () => [],
}));

it("takes files that are dropped on an empty collection", async () => {
  render(<ReadingFolderPage folderId="w1" />);
  const empty = await screen.findByRole("button", { name: /This folder is empty/ });
  fireEvent.drop(empty, { dataTransfer: { files: [new File(["%PDF"], "chapter 3.pdf"), new File(["%PDF"], "chapter 4.pdf")] } });
  expect(await screen.findByText("chapter 3.pdf")).toBeInTheDocument();
  expect(screen.getByText("chapter 4.pdf")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  fireEvent.click(empty);
  expect(await screen.findByText("Files, links and materials already in your library.")).toBeInTheDocument();
  expect(screen.queryByText("chapter 3.pdf")).toBeNull();
});
