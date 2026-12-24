import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { PracticeSession } from "@/components/learning/practice/PracticeSession";
import { PracticeImport } from "@/components/learning/practice/PracticeImport";
import i18n from "i18next";
import { initI18n } from "@/i18n/init";
import * as api from "@/lib/practice-api";

vi.mock("next/dynamic", () => ({
  default:
    () =>
    ({ content }: { content: string }) => <div>{content}</div>,
}));
vi.mock("@/lib/practice-api", async importOriginal => ({
  ...(await importOriginal<typeof api>()),
  getPracticeQuestion: vi.fn(),
  checkPracticeAnswer: vi.fn(),
  savePracticeReview: vi.fn(),
  previewPracticeImport: vi.fn(),
  commitPracticeImport: vi.fn(),
  downloadPracticeTemplate: vi.fn(),
}));
initI18n("en");
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.getPracticeQuestion).mockResolvedValue({
    entry: {
      id: 8,
      session_id: "lesson",
      session_title: "Lesson",
      turn_id: "",
      question_id: "q1",
      difficulty: "",
      user_answer: "",
      source: "deep_question",
      material_id: "",
      material_title: "",
      section_id: "",
      section_title: "",
      score_trend: "new",
      is_correct: false,
      resolved: false,
      bookmarked: false,
      followup_session_id: "",
      created_at: 100,
      updated_at: 100,
      question: "Which ocean?",
      options: { A: "Pacific", B: "Atlantic" },
      correct_answer: "B",
      right_options: ["B"],
      explanation: "Reference explanation",
      question_type: "single_choice",
    },
    state: { version: 2, review_count: 1, is_mistake: true, due_at: 100 },
  });
  vi.mocked(api.checkPracticeAnswer).mockResolvedValue({ correct: true });
  vi.mocked(api.savePracticeReview).mockResolvedValue({
    due_at: 200000,
    is_mistake: true,
    correct: true,
    rating: "good",
  });
});

it("hides reference answers, waits for the server, and only counts saved reviews", async () => {
  let finish!: (value: Awaited<ReturnType<typeof api.savePracticeReview>>) => void;
  vi.mocked(api.savePracticeReview).mockImplementation(
    () =>
      new Promise(resolve => {
        finish = resolve;
      }),
  );
  render(<PracticeSession ids={[8]} onClose={vi.fn()} />);
  await screen.findByText("Which ocean?");
  expect(screen.queryByText("Reference explanation")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("radio", { name: "B Atlantic" }));
  fireEvent.click(screen.getByRole("button", { name: "Check and reveal answer" }));
  await screen.findByText("Reference explanation");
  expect(api.checkPracticeAnswer).toHaveBeenCalledWith(8, "B", undefined);
  fireEvent.click(screen.getByRole("button", { name: "Remembered · Next question" }));
  expect(screen.queryByText("Practice complete")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Remembered · Next question" })).toBeDisabled();
  await act(async () =>
    finish({ due_at: 200000, is_mistake: true, correct: true, rating: "good" }),
  );
  expect(await screen.findByText("Practice complete")).toBeInTheDocument();
  expect(api.savePracticeReview).toHaveBeenCalledWith(
    8,
    expect.objectContaining({ version: 2, answer: "B", rating: "good" }),
    undefined,
  );
});

it("keeps a failed save retryable with the same submission ID", async () => {
  vi.mocked(api.savePracticeReview).mockRejectedValueOnce(new Error("Network interrupted"));
  render(<PracticeSession ids={[8]} onClose={vi.fn()} />);
  fireEvent.click(await screen.findByRole("radio", { name: "B Atlantic" }));
  fireEvent.click(screen.getByRole("button", { name: "Check and reveal answer" }));
  fireEvent.click(await screen.findByRole("button", { name: "Remembered · Next question" }));
  await screen.findByText("This step didn't finish this time. Try once more.");
  expect(screen.queryByText("Practice complete")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Remembered · Next question" }));
  await screen.findByText("Practice complete");
  expect(vi.mocked(api.savePracticeReview).mock.calls[0]).toEqual(
    vi.mocked(api.savePracticeReview).mock.calls[1],
  );
});

it("does not allow a success rating when the server marked the answer wrong", async () => {
  vi.mocked(api.checkPracticeAnswer).mockResolvedValue({ correct: false });
  render(<PracticeSession ids={[8]} onClose={vi.fn()} />);
  fireEvent.click(await screen.findByRole("radio", { name: "A Pacific" }));
  fireEvent.click(screen.getByRole("button", { name: "Check and reveal answer" }));
  await screen.findByText("Needs another try");
  expect(screen.queryByRole("button", { name: "Remembered · Next question" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Practice again" })).not.toBeDisabled();
});

it("requires reloading a stale question instead of retrying its old version", async () => {
  vi.mocked(api.savePracticeReview).mockRejectedValueOnce(
    new api.PracticeRequestError("Question changed", 409),
  );
  render(<PracticeSession ids={[8]} onClose={vi.fn()} />);
  fireEvent.click(await screen.findByRole("radio", { name: "B Atlantic" }));
  fireEvent.click(screen.getByRole("button", { name: "Check and reveal answer" }));
  fireEvent.click(await screen.findByRole("button", { name: "Remembered · Next question" }));
  fireEvent.click(await screen.findByRole("button", { name: "Reload question" }));
  await waitFor(() => expect(api.getPracticeQuestion).toHaveBeenCalledTimes(2));
  expect(screen.queryByText("Reference explanation")).not.toBeInTheDocument();
});

it("keeps forgotten questions in the round and removes only mastered questions", async () => {
  vi.mocked(api.checkPracticeAnswer).mockResolvedValueOnce({ correct: false });
  vi.mocked(api.savePracticeReview).mockResolvedValueOnce({ due_at: 200, is_mistake: true, correct: false, rating: "again" });
  render(<PracticeSession questions={[{ id: 8, content_workspace_id: "source-a" }]} onClose={vi.fn()} />);
  fireEvent.click(await screen.findByRole("radio", { name: "A Pacific" }));
  fireEvent.click(screen.getByRole("button", { name: "Check and reveal answer" }));
  fireEvent.click(await screen.findByRole("button", { name: "Practice again" }));
  await waitFor(() => expect(api.getPracticeQuestion).toHaveBeenCalledTimes(2));
  expect(screen.getByText("1 remaining")).toBeInTheDocument();
  expect(screen.queryByText("Practice complete")).not.toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "I already remember this" }));
  expect(await screen.findByText("Practice complete")).toBeInTheDocument();
  expect(api.savePracticeReview).toHaveBeenLastCalledWith(8, expect.objectContaining({ self_report: true, rating: "good" }), "source-a");
  expect(screen.getByText("0 remaining")).toBeInTheDocument();
});

it("loads and saves equal question IDs in their own workspaces", async () => {
  render(<PracticeSession questions={[{ id: 8, content_workspace_id: "" }, { id: 8, content_workspace_id: "other" }]} onClose={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "I already remember this" }));
  await waitFor(() => expect(api.getPracticeQuestion).toHaveBeenLastCalledWith(8, "other"));
  fireEvent.click(await screen.findByRole("button", { name: "I already remember this" }));
  await screen.findByText("Practice complete");
  expect(vi.mocked(api.savePracticeReview).mock.calls.map(call => call[2])).toEqual(["", "other"]);
});

it("offers no import when no row could be read", async () => {
  vi.mocked(api.previewPracticeImport).mockResolvedValue({
    token: null,
    total: 1,
    valid: 0,
    errors: [{ row: 3, message: "Answer is required" }],
    samples: [],
  });
  render(<PracticeImport onClose={vi.fn()} onImported={vi.fn()} initialTarget="bank" />);
  fireEvent.change(screen.getByLabelText(/Choose a question file/), {
    target: { files: [new File(["q,a"], "questions.csv")] },
  });
  expect(await screen.findByText(/Answer is required/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Confirm import" })).toBeDisabled();
  expect(api.commitPracticeImport).not.toHaveBeenCalled();
});

it("takes a question file that is dropped on it", async () => {
  vi.mocked(api.previewPracticeImport).mockResolvedValue({ token: "a".repeat(32), total: 1, valid: 1, errors: [], samples: [] });
  render(<PracticeImport onClose={vi.fn()} onImported={vi.fn()} initialTarget="mistakes" />);
  const file = new File(["q,a"], "mistakes.csv");
  const area = screen.getByRole("button", { name: /Drop a question file here/ }).parentElement!;
  fireEvent.dragOver(area, { dataTransfer: { types: ["Files"], files: [] } });
  expect(area).toHaveClass("border-primary");
  fireEvent.drop(area, { dataTransfer: { files: [file] } });
  expect(await screen.findByText(/mistakes\.csv/)).toHaveTextContent("1 of 1 rows are valid");
  expect(api.previewPracticeImport).toHaveBeenLastCalledWith(file, "mistakes", "");
  expect(area).not.toHaveClass("border-primary");
});

it("imports the readable rows and says which ones are left out", async () => {
  vi.mocked(api.previewPracticeImport).mockResolvedValue({
    token: "a".repeat(32),
    total: 3,
    valid: 2,
    errors: [
      { row: 4, message: "Question and correct answer are required" },
      { sheet: "判断", row: 4, message: "Question and correct answer are required" },
    ],
    samples: [],
  });
  vi.mocked(api.commitPracticeImport).mockResolvedValue({ created: 2, duplicates: 0 });
  const onImported = vi.fn();
  render(<PracticeImport onClose={vi.fn()} onImported={onImported} initialTarget="bank" />);
  fireEvent.change(screen.getByLabelText(/Choose a question file/), {
    target: { files: [new File(["q,a"], "questions.csv")] },
  });
  expect((await screen.findByText(/^These rows are left out/)).parentElement).toHaveTextContent(/Row 4: .+判断, row 4: /);
  fireEvent.click(screen.getByRole("button", { name: "Import the 2 valid questions" }));
  await waitFor(() => expect(onImported).toHaveBeenCalledOnce());
});

it("keeps a successful preview available when import saving fails", async () => {
  vi.mocked(api.previewPracticeImport).mockResolvedValue({
    token: "a".repeat(32),
    total: 1,
    valid: 1,
    errors: [],
    samples: [],
  });
  vi.mocked(api.commitPracticeImport)
    .mockRejectedValueOnce(new Error("Save unavailable"))
    .mockResolvedValueOnce({ created: 1, duplicates: 0 });
  const onImported = vi.fn();
  render(<PracticeImport onClose={vi.fn()} onImported={onImported} initialTarget="mistakes" />);
  fireEvent.change(screen.getByLabelText(/Choose a question file/), {
    target: { files: [new File(["q,a"], "questions.csv")] },
  });
  fireEvent.click(await screen.findByRole("button", { name: "Confirm import" }));
  await screen.findByText("This step didn't finish this time. Try once more.");
  expect(onImported).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Confirm import" }));
  await waitFor(() => expect(onImported).toHaveBeenCalledOnce());
  expect(api.previewPracticeImport).toHaveBeenCalledWith(expect.any(File), "mistakes", "");
});

it("shows a true/false question and its answer in the reader's language", async () => {
  const question = await vi.mocked(api.getPracticeQuestion)(8);
  vi.mocked(api.getPracticeQuestion).mockResolvedValue({
    ...question,
    entry: {
      ...question.entry,
      question: "地球绕太阳转",
      question_type: "true_false",
      options: { T: "True", F: "False" },
      correct_answer: "T",
      explanation: "",
    },
  });
  await act(async () => void (await i18n.changeLanguage("zh")));
  try {
    render(<PracticeSession ids={[8]} onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("radio", { name: "T 对" }));
    fireEvent.click(screen.getByRole("button", { name: "提交并查看答案" }));
    await screen.findByRole("button", { name: "记住了 · 下一题" });
    expect(document.body.textContent).toMatch(/T\W*对/);
    expect(document.body.textContent).not.toMatch(/True|False/);
  } finally {
    await act(async () => void (await i18n.changeLanguage("en")));
  }
});

it("names the wording of the right option, not only its letter", async () => {
  render(<PracticeSession ids={[8]} onClose={vi.fn()} />);
  fireEvent.click(await screen.findByRole("radio", { name: "A Pacific" }));
  fireEvent.click(screen.getByRole("button", { name: "Check and reveal answer" }));
  const verdict = (await screen.findByText("Correct")).parentElement;
  expect(verdict?.textContent).toMatch(/B\W* Atlantic/);
});

it("says in the reader's language what to change in a refused question file", async () => {
  vi.mocked(api.previewPracticeImport)
    .mockResolvedValueOnce({
      token: null,
      total: 1,
      valid: 0,
      errors: [{ row: 2, message: "Question and correct answer are required" }],
      samples: [],
    })
    .mockRejectedValueOnce(new api.PracticeRequestError("The file is empty", 422))
    .mockRejectedValueOnce(new api.PracticeRequestError("'gb18030' codec can't decode byte 0x80", 422));
  await act(async () => void (await i18n.changeLanguage("zh")));
  try {
    render(<PracticeImport onClose={vi.fn()} onImported={vi.fn()} initialTarget="bank" />);
    const choose = () =>
      fireEvent.change(screen.getByLabelText(/选择题目文件/), {
        target: { files: [new File(["q,a"], "questions.csv")] },
      });
    choose();
    expect(await screen.findByText("第 2 行: 题目和正确答案都要填")).toBeInTheDocument();
    choose();
    expect(await screen.findByText("这个文件是空的")).toBeInTheDocument();
    choose();
    expect(await screen.findByText(/^这个文件读不出来。/)).toBeInTheDocument();
    expect(screen.queryByText(/codec/)).not.toBeInTheDocument();
  } finally {
    await act(async () => void (await i18n.changeLanguage("en")));
  }
});

it("offers true and false as a choice when a saved question has no options", async () => {
  const saved = await vi.mocked(api.getPracticeQuestion)(8);
  vi.mocked(api.getPracticeQuestion).mockResolvedValue({
    ...saved,
    entry: {
      ...saved.entry,
      question_type: "concept",
      options: {},
      correct_answer: "true",
      right_options: [],
    },
  });
  render(<PracticeSession ids={[8]} onClose={vi.fn()} />);
  fireEvent.click(await screen.findByRole("radio", { name: "True" }));
  expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Check and reveal answer" }));
  await screen.findByText("Correct");
  expect(api.checkPracticeAnswer).toHaveBeenCalledWith(8, "true", undefined);
});

it("lets several options be chosen when several are right", async () => {
  const saved = await vi.mocked(api.getPracticeQuestion)(8);
  vi.mocked(api.getPracticeQuestion).mockResolvedValue({
    ...saved,
    entry: { ...saved.entry, correct_answer: "A、B", right_options: ["A", "B"] },
  });
  render(<PracticeSession ids={[8]} onClose={vi.fn()} />);
  fireEvent.click(await screen.findByRole("checkbox", { name: "A Pacific" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "B Atlantic" }));
  fireEvent.click(screen.getByRole("button", { name: "Check and reveal answer" }));
  await screen.findByText("Correct");
  expect(api.checkPracticeAnswer).toHaveBeenCalledWith(8, "A,B", undefined);
});
