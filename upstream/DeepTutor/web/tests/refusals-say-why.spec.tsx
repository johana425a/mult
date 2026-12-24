import { readFileSync } from "node:fs";
import path from "node:path";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import i18n from "i18next";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ProviderModelDiscovery } from "@/components/settings/ProviderModelDiscovery";
import DataMigrationSettingsSection from "@/features/settings/sections/DataMigrationSettingsSection";
import WorkspaceSettingsSection from "@/features/settings/sections/WorkspaceSettingsSection";
import { SettingsProvider, defaultCatalog, useSettings } from "@/features/settings/store/SettingsStore";
import { initI18n } from "@/i18n/init";
import { importCoWriterDocx } from "@/lib/co-writer-api";
import { tellFailure } from "@/lib/done-or-told";
import { calmActionError, settingsErrorText } from "@/lib/learner-copy";
import { calmToast } from "@/lib/learner-failure";
import { fetchMasteryTopics } from "@/lib/learning-api";
import { type Notification, subscribeNotifications } from "@/lib/notifications";
import { readingFailureMessage } from "@/lib/reading-failure";
import { fileProblem } from "@/lib/reading-notes";
import refusedRequestRows from "./fixtures/refused-requests.json";

const refusedRequests = refusedRequestRows as [string, string][];

initI18n("zh");

const mocks = vi.hoisted(() => ({ catalog: vi.fn(), pick: vi.fn() }));
vi.mock("@/context/AppShellContext", () => ({ useAppShell: () => ({}) }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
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

  // tests/test_refused_requests.py makes the services say exactly these sentences.
  it.each(refusedRequests)("%s", (sentence, chinese) => {
    expect(settingsErrorText(new Error(sentence))).toBe(chinese);
    expect(calmActionError(new Error(sentence))).toBe(chinese);
  });

  it("reaches the learner although a file name looks like a code", () => {
    const shown: Notification[] = [];
    const stop = subscribeNotifications((notice) => shown.push(notice));
    tellFailure(new Error("'chapter_1_notes.pdf' already exists in the target folder"), "save");
    stop();
    const drawn = calmToast(shown[0].message, shown[0].tone, "zh");
    expect(drawn.message).toBe("那个文件夹里已经有叫“chapter_1_notes.pdf”的文件了。");
  });

  // tests/test_word_drafts.py makes the import say these sentences.
  it.each([
    [importCoWriterDocx, "坏.docx is not a valid Word document. Please open it in Word and save it as a new .docx file.",
      "“坏.docx”不是 Word 文档，或者已经损坏。请在 Word 里打开它，另存为新的 .docx，再导入。"],
    [importCoWriterDocx, "长.docx exceeds the Co-Writer character limit (600,000 characters).",
      "“长.docx”太长，一份草稿最多放 600,000 个字符。请在 Word 里分成几份，再一份一份导入。"],
    [() => fetchMasteryTopics(), "Active learning turn could not be stopped before changing this path",
      "导师还在回答，没能停下来，所以没有改动这个学习目标。请稍等一会儿再试。"],
  ])("is found behind what the page puts in front of it (%#)", async (ask, detail, chinese) => {
    vi.stubGlobal("fetch", () => answer({ detail }, 409));
    const refused = await ask(new File(["x"], "坏.docx")).then(() => null, (error: unknown) => error);
    expect(calmActionError(refused)).toBe(chinese);
    vi.stubGlobal("fetch", () => answer({ detail: "list index out of range" }, 500));
    const failed = await ask(new File(["x"], "坏.docx")).then(() => null, (error: unknown) => error);
    expect(calmActionError(failed)).toMatch(/^[^A-Za-z]+$/);
  });

  it("stays the calm line when the service gave no reason a learner could use", () => {
    for (const text of ["Failed to fetch", "Traceback (most recent call last)", "Request failed (500)", "HTTP 502"]) {
      expect(calmActionError(new Error(text), "save")).toMatch(/^[^A-Za-z]+$/);
      expect(settingsErrorText(new Error(text), "save")).toMatch(/^[^A-Za-z]+$/);
    }
    // An error page in place of the service's answer.
    expect(settingsErrorText(new SyntaxError("Unexpected token '<', \"<html>\" is not valid JSON"))).toMatch(/^[^A-Za-z]+$/);
  });

  it("keeps on a settings page what names the program in the way", () => {
    const blocked = "[WinError 32] The process cannot access the file: D:\\Notes\\chat.db";
    expect(settingsErrorText(new Error(blocked))).toContain("chat.db");
  });

  it("is found there too when its translation stands among the words of the pages", () => {
    const speech = "Speech authentication failed. Check the API key and its region.";
    expect(settingsErrorText(new Error(speech))).toBe(i18n.t(speech));
    expect(i18n.t(speech)).toMatch(/[\u3400-\u9fff]/);
  });

  it("stands beside a recording that could not be written down, but not what was meant for the log", () => {
    const told = (error_detail: string) =>
      readingFailureMessage({ error_code: "media_transcription_failed", error_detail }, i18n.t);
    const quota = "Speech quota or rate limit was reached. Check your balance and quota, or retry later.";
    expect(told(quota)).toBe(i18n.t(quota));
    expect(told("STT request error: sk-1")).toMatch(/^[^A-Za-z]+$/);
  });

  it("stands beside an address that gave nothing to read", () => {
    const told = (error_code: string, error_detail = "HTTP 503 from https://example.org") =>
      readingFailureMessage({ error_code, error_detail }, i18n.t);
    const importer = readFileSync(path.resolve("../deeptutor/reading/ingestion.py"), "utf8");
    const codes = [...importer.matchAll(/"(web_(?:page|file)_\w+)"/g)].map((found) => found[1]);
    expect(codes.length).toBeGreaterThan(7);
    const sentences = codes.map((code) => told(code).replace("PDF", ""));
    expect(new Set(sentences).size).toBe(codes.length);
    for (const sentence of sentences) expect(sentence).toMatch(/^[^A-Za-z]+$/);
    expect(sentences).not.toContain(told("web_fetch_failed"));
    // A document behind the address is refused with the words of an upload.
    expect(told("reading_import_failed", "locked")).toBe(i18n.t(fileProblem("locked")!));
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

  it("say what a provider still needs, and nothing of an answer that nobody can read", async () => {
    const provider = { binding: "custom", base_url: "https://example.test/v1" };
    vi.stubGlobal("fetch", () => answer({ detail: "Saved credentials were not found. Enter the key again." }, 400));
    render(<ProviderModelDiscovery input={provider} />);
    fireEvent.click(screen.getByRole("button", { name: i18n.t("Test provider connection") }));
    expect(await screen.findByText("找不到保存过的密钥。请重新输入一次。")).toBeVisible();
    vi.stubGlobal("fetch", () => Promise.resolve(new Response("<html>502 Bad Gateway</html>", { status: 502 })));
    fireEvent.click(screen.getByRole("button", { name: i18n.t("Test provider connection") }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent(/^[^A-Za-z]+$/));
  });

  it("say why a model was not saved, not the number of the answer", async () => {
    function SaveTaskModel() {
      const { applyService, settingsLoading, toast } = useSettings();
      return <button disabled={settingsLoading} onClick={() => void applyService("task")}>{toast || "save"}</button>;
    }
    vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input instanceof Request ? input.url : input), window.location.origin);
      if (init?.method === "POST") return answer({ detail: "Choose a configured task model first." }, 400);
      return url.pathname === "/api/settings"
        ? answer({ catalog: defaultCatalog(), ui: { theme: "cream", language: "zh" } })
        : answer({ draft: null });
    });
    render(<SettingsProvider><SaveTaskModel /></SettingsProvider>);
    await waitFor(() => expect(screen.getByRole("button")).toBeEnabled());
    fireEvent.click(screen.getByRole("button"));
    expect(await screen.findByText("应用失败：请先选一个已经配置好的后台任务模型。")).toBeVisible();
  });

  it("say why a folder could not be opened or a workspace not listed", async () => {
    mocks.catalog.mockRejectedValue(new TypeError("Failed to fetch"));
    render(<WorkspaceSettingsSection />);
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/^[^A-Za-z]+$/));
  });
});
