import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import QuizBlock, {
  type QuizAttemptArgs,
} from "@/app/(workspace)/learning/books/components/blocks/QuizBlock";
import type { Block, QuizAttempt } from "@/lib/book-types";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => `[${key}]` }),
}));
vi.mock("@/components/common/MarkdownRenderer", () => ({
  default: ({ content }: { content: string }) => <span>{content}</span>,
}));

const CHOICE = {
  question_id: "q1",
  question: "Km 的含义",
  question_type: "choice",
  options: { A: "半速底物浓度", B: "最大速度" },
  correct_answer: "A",
  difficulty: "medium",
};
const TRUE_FALSE = {
  question_id: "q2",
  question: "酶降低活化能",
  question_type: "concept",
  options: {},
  correct_answer: "true",
};

function show(question: object, attempts: Partial<QuizAttempt>[] = []) {
  const onAttempt = vi.fn<(block: Block, args: QuizAttemptArgs) => void>();
  render(
    <QuizBlock
      block={{ id: "b1", payload: { questions: [question] } } as unknown as Block}
      onAttempt={onAttempt}
      attempts={attempts as QuizAttempt[]}
    />,
  );
  return () => onAttempt.mock.calls.map(([, args]) => args);
}

const press = (name: RegExp | string) =>
  fireEvent.click(screen.getByRole("button", { name }));

describe("a quiz inside a book chapter", () => {
  it("records the option the reader checked, once", () => {
    const recorded = show(CHOICE);
    press(/最大速度/);
    expect(recorded()).toEqual([]);
    press("[Check answer]");
    expect(recorded()).toEqual([
      { questionId: "q1", userAnswer: "B", isCorrect: false },
    ]);
    // The right one is green now; clicking it is no answer.
    press(/半速底物浓度/);
    expect(recorded()).toHaveLength(1);
    expect(screen.getByRole("button", { name: /最大速度/ })).toHaveProperty(
      "disabled",
      true,
    );
  });

  it("takes a second answer as a second attempt", () => {
    const recorded = show(CHOICE, [
      { block_id: "b1", question_id: "q1", user_answer: "B", is_correct: false },
    ]);
    press("[Answer again]");
    press(/半速底物浓度/);
    press("[Check answer]");
    expect(recorded()).toEqual([
      { questionId: "q1", userAnswer: "A", isCorrect: true },
    ]);
  });

  it("does not count what is picked after the solution was shown", () => {
    const recorded = show(CHOICE);
    press("[Reveal answer]");
    press("[Answer again]");
    press(/半速底物浓度/);
    press("[Check answer]");
    expect(recorded()).toEqual([]);
  });

  it("lets a true or false question be answered and grades it", () => {
    const recorded = show(TRUE_FALSE);
    press("[False]");
    press("[Check answer]");
    expect(recorded()).toEqual([
      { questionId: "q2", userAnswer: "false", isCorrect: false },
    ]);
    expect(screen.getByText("[Answer]:").textContent).toContain("[True]");
    expect(screen.queryByText("[Got it right]")).toBeNull();
  });

  it("calls nothing wrong when the key names none of the options", () => {
    const recorded = show({ ...CHOICE, correct_answer: "以上都对" });
    press(/最大速度/);
    press("[Check answer]");
    expect(recorded()[0]?.isCorrect).toBeUndefined();
  });

  it("asks for a written answer when a choice question has no options", () => {
    show({ ...CHOICE, options: {} });
    press("[Reveal answer]");
    expect(screen.getByRole("button", { name: "[Got it right]" })).toBeTruthy();
  });

  it("names the difficulty in the language of the page", () => {
    show(CHOICE);
    expect(screen.getByText("[Medium]")).toBeTruthy();
  });
});
