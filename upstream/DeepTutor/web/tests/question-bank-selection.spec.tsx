import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import QuestionBankSection from "@/components/space/question-bank/QuestionBankSection";
import { initI18n } from "@/i18n/init";
import { askConfirm } from "@/lib/ask-confirm";
import { deleteCategory, deleteNotebookEntry, listNotebookEntries } from "@/lib/notebook-api";

initI18n("zh");

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/ask-confirm", () => ({ askConfirm: vi.fn(async () => true) }));
vi.mock("@/lib/notebook-api", async (original) => ({
  ...(await original<typeof import("@/lib/notebook-api")>()),
  listNotebookEntries: vi.fn(),
  getQuestionBankStats: vi.fn(async () => ({
    total: 3, wrong: 0, unresolved: 0, bookmarked: 0, uncategorized: 3,
  })),
  listCategories: vi.fn(async () => [{ id: 7, name: "酶", created_at: 1, entry_count: 2 }]),
  listQuestionBankMaterials: vi.fn(async () => []),
  deleteNotebookEntry: vi.fn(async () => undefined),
  deleteCategory: vi.fn(async () => undefined),
}));

const entry = (id: number) => ({
  id, session_id: "", session_title: "", turn_id: "", question_id: String(id),
  question: `第 ${id} 题`, question_type: "short_answer", options: {}, correct_answer: "",
  explanation: "", difficulty: "", user_answer: "", source: "imported", material_id: "",
  material_title: "", section_id: "", section_title: "", score_trend: "new", is_correct: false,
  resolved: false, bookmarked: false, followup_session_id: "", created_at: 1, updated_at: 1,
});

let rows: ReturnType<typeof entry>[] = [];
beforeEach(() => {
  vi.clearAllMocks();
  rows = [entry(1), entry(2), entry(3)];
  vi.mocked(listNotebookEntries).mockImplementation(
    async () => ({ items: rows, total: rows.length }) as never,
  );
});

/** Chooses the first two questions and returns the bar that then appears. */
async function chooseTwo(onPractice = vi.fn()) {
  render(<QuestionBankSection embedded onPractice={onPractice} />);
  const boxes = await screen.findAllByRole("checkbox", { name: "选择" });
  fireEvent.click(boxes[0]);
  fireEvent.click(boxes[1]);
  return within(screen.getByText("2 项已选").closest("div")!);
}

it("practises the chosen questions from the bar that stays in sight", async () => {
  const onPractice = vi.fn();
  const bar = await chooseTwo(onPractice);
  fireEvent.click(bar.getByRole("button", { name: "练习" }));
  expect(onPractice).toHaveBeenCalledExactlyOnceWith([1, 2]);
});

it("deletes the chosen questions after one question, and one failure keeps none of the others", async () => {
  vi.mocked(deleteNotebookEntry).mockImplementation(async (id) => {
    if (id === 1) throw new Error("offline");
    rows = rows.filter((row) => row.id !== id);
  });
  const bar = await chooseTwo();
  fireEvent.click(bar.getByRole("button", { name: "删除" }));

  await waitFor(() => expect(screen.queryByText("第 2 题")).toBeNull());
  expect(askConfirm).toHaveBeenCalledExactlyOnceWith("删除选中的 2 道题？删除后无法恢复。");
  expect(vi.mocked(deleteNotebookEntry).mock.calls.map(([id]) => id)).toEqual([1, 2]);
  // The one that is still there stays chosen for another try.
  expect(screen.getByText("1 项已选")).toBeInTheDocument();
});

it("deletes nothing after a no", async () => {
  vi.mocked(askConfirm).mockResolvedValueOnce(false);
  const bar = await chooseTwo();
  fireEvent.click(bar.getByRole("button", { name: "删除" }));
  await waitFor(() => expect(askConfirm).toHaveBeenCalled());
  expect(deleteNotebookEntry).not.toHaveBeenCalled();
});

it("says which tag is about to be deleted", async () => {
  render(<QuestionBankSection embedded />);
  fireEvent.click(await screen.findByRole("button", { name: "管理标签" }));
  const row = screen.getByRole("button", { name: "重命名" }).closest("div")!;
  fireEvent.click(within(row).getByRole("button", { name: "删除" }));
  await waitFor(() => expect(deleteCategory).toHaveBeenCalledWith(7));
  expect(askConfirm).toHaveBeenCalledExactlyOnceWith("删除标签“酶”？题目本身仍保留在题库中。");
});
