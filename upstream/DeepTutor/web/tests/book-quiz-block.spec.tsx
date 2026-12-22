import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import i18n from "i18next";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

vi.mock("@/components/common/MarkdownRenderer", () => ({
  default: ({ content }: { content: string }) => <span>{content}</span>,
}));

import QuizBlock from "@/app/(workspace)/learning/books/components/blocks/QuizBlock";
import { initI18n } from "@/i18n/init";
import type { Block } from "@/lib/book-types";

initI18n("zh");
beforeEach(() => i18n.changeLanguage("zh"));
afterEach(cleanup);

function show(question: Record<string, unknown>) {
  const onAttempt = vi.fn();
  const block = { id: "b1", type: "quiz", payload: { questions: [question] } } as unknown as Block;
  render(<QuizBlock block={block} onAttempt={onAttempt} />);
  return () => onAttempt.mock.calls.map(([, args]) => args);
}

it("lets the reader answer a true-or-false statement", () => {
  const attempts = show({
    question_id: "q1", question: "糖酵解在线粒体内膜上进行。", question_type: "concept",
    correct_answer: "false", difficulty: "easy",
  });
  expect(screen.getByText("简单")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "对" }));
  fireEvent.click(screen.getByRole("button", { name: "检查答案" }));
  expect(attempts()).toEqual([{ questionId: "q1", userAnswer: "TRUE", isCorrect: false }]);
  expect(screen.queryByText("答对了")).not.toBeInTheDocument();
});

it("does not count an option picked after the answer was shown", () => {
  const attempts = show({
    question_id: "q2", question: "在哪里？", question_type: "choice",
    options: { A: "基质", B: "内膜" }, correct_answer: "A",
  });
  fireEvent.click(screen.getByRole("button", { name: "显示答案" }));
  fireEvent.click(screen.getByRole("button", { name: /基质/ }));
  expect(attempts()).toEqual([]);
});

it("asks the reader to grade a question that has nothing to pick", () => {
  const attempts = show({
    question_id: "q3", question: "为什么？", question_type: "choice", options: null, correct_answer: "因为缺氧。",
  });
  fireEvent.click(screen.getByRole("button", { name: "显示答案" }));
  fireEvent.click(screen.getByRole("button", { name: "答对了" }));
  expect(attempts()).toEqual([{ questionId: "q3", userAnswer: "self:correct", isCorrect: true }]);
});

it("records the reader's first answer only, not a pick made after seeing the solution", () => {
  const question = {
    question_id: "q4", question: "在哪里？", question_type: "choice",
    options: { A: "基质", B: "内膜" }, correct_answer: "A",
  };
  const retry = () => {
    fireEvent.click(screen.getByRole("button", { name: "隐藏答案" }));
    expect(screen.getByText(/答案已经看过/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /基质/ }));
    fireEvent.click(screen.getByRole("button", { name: "检查答案" }));
  };
  const wrongFirst = show(question);
  fireEvent.click(screen.getByRole("button", { name: /内膜/ }));
  fireEvent.click(screen.getByRole("button", { name: "检查答案" }));
  retry();
  expect(wrongFirst()).toEqual([{ questionId: "q4", userAnswer: "B", isCorrect: false }]);
  cleanup();

  const peeked = show(question);
  fireEvent.click(screen.getByRole("button", { name: "显示答案" }));
  retry();
  expect(peeked()).toEqual([]);
});
