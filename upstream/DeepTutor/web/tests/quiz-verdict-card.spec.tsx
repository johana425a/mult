import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import i18n from "i18next";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  lookupNotebookEntry: vi.fn(),
  upsertNotebookEntry: vi.fn(),
  updateNotebookEntry: vi.fn(async () => undefined),
  listCategories: vi.fn(async () => []),
  recordQuizResults: vi.fn(async () => undefined),
  startQuizJudge: vi.fn(),
  readFileAsBase64: vi.fn(),
}));
vi.mock("@/lib/notebook-api", async (original) => ({
  ...(await original<typeof import("@/lib/notebook-api")>()),
  lookupNotebookEntry: api.lookupNotebookEntry,
  upsertNotebookEntry: api.upsertNotebookEntry,
  updateNotebookEntry: api.updateNotebookEntry,
  listCategories: api.listCategories,
}));
vi.mock("@/lib/session-api", async (original) => ({
  ...(await original<typeof import("@/lib/session-api")>()),
  recordQuizResults: api.recordQuizResults,
}));
vi.mock("@/lib/workspace-drafts", () => ({
  openWorkspaceDraft: vi.fn(async () => ({
    load: vi.fn(async () => ({ text: "", attachments: [] })),
    save: vi.fn(async () => undefined),
    clearIf: vi.fn(async () => true),
  })),
}));
vi.mock("@/lib/quiz-judge", () => ({
  startQuizJudge: api.startQuizJudge,
  readFileAsBase64: api.readFileAsBase64,
}));

import QuizViewer from "@/components/quiz/QuizViewer";
import { QuizFollowupProvider } from "@/context/QuizFollowupContext";
import { initI18n } from "@/i18n/init";
import * as notifications from "@/lib/notifications";
import type { QuizQuestion } from "@/lib/quiz-types";

initI18n("zh");
const WRITTEN = {
  question_id: "q_1",
  question: "为什么缺氧时柠檬酸循环会停？",
  question_type: "short_answer",
  correct_answer: "NAD+ 不足。",
  explanation: "",
} as unknown as QuizQuestion;

function show(sessionId: string) {
  return render(
    <QuizFollowupProvider>
      <QuizViewer questions={[WRITTEN]} sessionId={sessionId} turnId="t1" />
    </QuizFollowupProvider>,
  );
}
/** Lets the saves that are still under way finish. */
const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
const saved = () => api.upsertNotebookEntry.mock.calls.map(([entry]) => [entry.result, entry.is_correct]);

beforeEach(async () => {
  await i18n.changeLanguage("zh");
  vi.clearAllMocks();
  api.lookupNotebookEntry.mockResolvedValue(null);
  api.upsertNotebookEntry.mockResolvedValue({ id: 7, bookmarked: false, user_answer_images: [] });
});
afterEach(cleanup);

async function answer(text: string) {
  const field = await screen.findByRole("textbox");
  fireEvent.change(field, { target: { value: text } });
  const check = screen.getByRole("button", { name: "检查答案" });
  await waitFor(() => expect(check).toBeEnabled());
  fireEvent.click(check);
  await waitFor(() => expect(api.upsertNotebookEntry).toHaveBeenCalledTimes(1));
  await settle();
}

it("saves a written answer unjudged, then what the learner says, and reports the quiz once", async () => {
  show("s1");
  await answer("NADH 不能变回 NAD+，脱氢反应停下来。");
  expect(saved()).toEqual([["ungraded", false]]);
  expect(screen.getByText("未评分")).toBeInTheDocument();
  await waitFor(() => expect(api.recordQuizResults).toHaveBeenCalledTimes(1));
  expect(api.recordQuizResults.mock.calls[0][1 as never]).toMatchObject([{ result: "ungraded", is_correct: false }]);

  fireEvent.click(screen.getByRole("button", { name: "答对了" }));
  await waitFor(() => expect(saved()).toEqual([["ungraded", false], ["correct", true]]));
  expect(screen.getByText("正确")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "答对了" })).toHaveAttribute("aria-pressed", "true");
  await settle();
  expect(api.recordQuizResults).toHaveBeenCalledTimes(1);
});

it("takes the verdict of the AI judge", async () => {
  api.startQuizJudge.mockImplementation((_request, handlers) => {
    queueMicrotask(() => handlers.onDone("⚠️ 部分正确：没有提到脱氢反应。", true));
    return { close: vi.fn(), cancel: vi.fn() };
  });
  show("s2");
  await answer("因为没有氧气。");
  fireEvent.click(screen.getByRole("button", { name: "AI 评判" }));
  await waitFor(() => expect(saved().at(-1)).toEqual(["partial", false]));
  await settle();
  expect(screen.getByText("部分正确")).toBeInTheDocument();
});

it("keeps the question open when the AI judge did not see every picture", async () => {
  api.startQuizJudge.mockImplementation((_request, handlers) => {
    queueMicrotask(() => handlers.onDone("❌ 不正确：没有看到图片，评判可能不完整。", false));
    return { close: vi.fn(), cancel: vi.fn() };
  });
  show("s-unseen");
  await answer("见图。");
  fireEvent.click(screen.getByRole("button", { name: "AI 评判" }));
  expect(await screen.findByText(/没有看到图片/)).toBeInTheDocument();
  await settle();
  expect(saved().at(-1)).toEqual(["ungraded", false]);
  expect(screen.getByRole("button", { name: "答对了" })).toBeInTheDocument();
});

it.each([
  ["The model connection was interrupted. Check the network or proxy and retry; the selected model has not been changed.",
    "和模型服务的连接中断了。请检查网络或代理后再试。"],
  ["AI judgment stopped.", "已停止 AI 评判。"],
  ["AI judge connection error.", "这一步这次没完成，可以再试一次。"],
])("says in the learner's language why there is no judgment: %s", async (reason, shown) => {
  api.startQuizJudge.mockImplementation((_request, handlers) => {
    queueMicrotask(() => {
      handlers.onChunk("✅ 正确");
      handlers.onError(reason);
    });
    return { close: vi.fn(), cancel: vi.fn() };
  });
  show(`s-${shown}`);
  await answer("因为没有氧气。");
  fireEvent.click(screen.getByRole("button", { name: "AI 评判" }));
  expect(await screen.findByText(shown)).toBeInTheDocument();
  // Half a judgment is not a verdict.
  expect(saved().at(-1)).toEqual(["ungraded", false]);
});

it("shows the stored verdict after a reload", async () => {
  api.lookupNotebookEntry.mockResolvedValue({
    id: 7, bookmarked: false, user_answer: "没有氧气。", user_answer_images: [], result: "correct", is_correct: true,
  });
  show("s3");
  expect(await screen.findByText("正确")).toBeInTheDocument();
  expect(api.upsertNotebookEntry).not.toHaveBeenCalled();
});

it("keeps the photos it could read and names the one it could not", async () => {
  const notify = vi.spyOn(notifications, "notify");
  URL.createObjectURL = () => "blob:photo";
  URL.revokeObjectURL = () => undefined;
  api.readFileAsBase64.mockImplementation(async (file: File) => {
    if (file.name === "云端.jpg") throw new DOMException("gone", "NotFoundError");
    return { base64: "QQ==", mime: "image/jpeg", name: file.name };
  });
  const { container } = show("s9");
  await screen.findByRole("textbox");
  const files = ["第1页.jpg", "云端.jpg"].map((name) => new File(["x"], name, { type: "image/jpeg" }));
  fireEvent.change(container.querySelector<HTMLInputElement>("input[type=file]")!, { target: { files } });
  await waitFor(() => expect(container.querySelectorAll('img[src="blob:photo"]')).toHaveLength(1));
  expect(notify).toHaveBeenCalledExactlyOnceWith(expect.stringContaining("“云端.jpg”读不出来"), { tone: "error" });
  notify.mockRestore();
});
