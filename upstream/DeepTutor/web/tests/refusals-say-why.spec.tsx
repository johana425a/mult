import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import i18n from "i18next";
import { beforeEach, describe, expect, it, vi } from "vitest";

import DataMigrationSettingsSection from "@/features/settings/sections/DataMigrationSettingsSection";
import WorkspaceSettingsSection from "@/features/settings/sections/WorkspaceSettingsSection";
import { initI18n } from "@/i18n/init";
import { tellFailure } from "@/lib/done-or-told";
import { calmActionError, settingsErrorText } from "@/lib/learner-copy";
import { calmToast } from "@/lib/learner-failure";
import { type Notification, subscribeNotifications } from "@/lib/notifications";

initI18n("zh");

const mocks = vi.hoisted(() => ({ catalog: vi.fn(), pick: vi.fn() }));
vi.mock("@/components/workspaces/WorkspaceResourcePicker", () => ({ WorkspaceResourcePicker: () => null }));
vi.mock("@/components/workspaces/SystemWorkspaceSnapshot", () => ({ SystemWorkspaceSnapshot: () => null }));
vi.mock("@/hooks/useChatWorkspaces", () => ({ useChatWorkspaces: () => ({ workspaces: [] }) }));
vi.mock("@/lib/deepsteam-desktop", async (original) => ({
  ...(await original<object>()),
  canPickWorkspaceDirectory: () => true,
  pickWorkspaceDirectory: mocks.pick,
}));
vi.mock("@/lib/workspaces-api", async (original) => ({
  ...(await original<object>()),
  getWorkspaceCatalog: mocks.catalog,
}));

const [WAIT, WAIT_ZH] = [
  "Wait for active conversations before migrating data.",
  "还有对话正在回答。请等它们写完，再迁移。",
];
const [SAME, SAME_ZH] = [
  "Choose a different destination workspace.",
  "来源和目标是同一个工作区。请选另一个目标工作区。",
];
const [BOOKS, BOOKS_ZH] = [
  "Destination already contains Books data. Choose an empty workspace.",
  "目标工作区里已经有书籍的数据。请选一个没有这类数据的工作区。",
];

const answer = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));

beforeEach(async () => {
  vi.resetAllMocks();
  mocks.catalog.mockResolvedValue({ root: "D:\\Root", workspaces: [] });
  if (i18n.language !== "zh") await i18n.changeLanguage("zh");
});

describe("a refusal", () => {
  it("gives every reason, not one general line", () => {
    expect(calmActionError(new Error([WAIT, BOOKS, SAME].join("; ")))).toBe(WAIT_ZH + BOOKS_ZH + SAME_ZH);
  });

  it("reaches the learner although a file name looks like a code", () => {
    const shown: Notification[] = [];
    const stop = subscribeNotifications((notice) => shown.push(notice));
    tellFailure(new Error("'chapter_1_notes.pdf' already exists in the target folder"), "save");
    stop();
    const drawn = calmToast(shown[0].message, shown[0].tone, "zh");
    expect(drawn.message).toBe("那个文件夹里已经有叫“chapter_1_notes.pdf”的文件了。");
  });

  it("stays the calm line when the service gave no reason a learner could use", () => {
    for (const text of ["Failed to fetch", "Traceback (most recent call last)", "Request failed (500)"]) {
      expect(calmActionError(new Error(text), "save")).toMatch(/^[^A-Za-z]+$/);
      expect(settingsErrorText(new Error(text), "save")).toMatch(/^[^A-Za-z]+$/);
    }
  });

  it("keeps on a settings page what names the program in the way", () => {
    const blocked = "[WinError 32] The process cannot access the file: D:\\Notes\\chat.db";
    expect(settingsErrorText(new Error(blocked))).toContain("chat.db");
  });
});

describe("the settings pages in Chinese", () => {
  it("say why data cannot be moved", async () => {
    const feature = { feature: "book", label: "Books", path: "D:\\Notes\\book", files: 3, bytes: 1, error: "" };
    const damaged = { ...feature, feature: "chat", error: "Database verification failed: chat_history.db" };
    vi.stubGlobal("fetch", (input: RequestInfo | URL) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/discover")) return answer({ features: [feature, damaged], historical: [], session_backend: "sqlite" });
      if (url.includes("/preview"))
        return answer({ features: ["book"], dependencies: [], sessions: 0, files: 3, bytes: 1, blockers: [WAIT, BOOKS] });
      if (url.includes("/export")) return answer({ detail: WAIT }, 409);
      return answer({ operations: [{ id: "o1", status: "failed", created_at: "2026-12-23T00:00:00Z", error: SAME }] });
    });
    render(<DataMigrationSettingsSection />);
    expect(await screen.findByText(SAME_ZH)).toBeVisible();
    expect(screen.getByText(/chat_history\.db/)).not.toHaveTextContent("Database");
    fireEvent.click(screen.getAllByRole("checkbox")[0]);
    fireEvent.click(screen.getByRole("button", { name: "预览迁移" }));
    expect(await screen.findByText(WAIT_ZH)).toBeVisible();
    expect(screen.getByText(BOOKS_ZH)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "导出所选数据" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(WAIT_ZH);
  });

  it("say why a folder could not be opened or a workspace not listed", async () => {
    mocks.catalog.mockRejectedValue(new TypeError("Failed to fetch"));
    render(<WorkspaceSettingsSection />);
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/^[^A-Za-z]+$/));
  });
});
