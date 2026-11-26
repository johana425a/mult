import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { language: "en" },
  }),
}));

import MasteryQuestionCard from "../components/chat/home/MasteryQuestionCard";

const question = {
  questionId: "q-broken",
  prompt: "Which one?",
  questionType: "choice",
  objectiveName: "obj",
  difficulty: "medium",
  attempt: 1,
  options: [],
  allowFreeText: false,
  leadIn: "",
  leadInVersion: 0,
  teachingText: "",
  sourceFooter: "",
  glossaryWarnings: [],
  glossaryScope: "",
};

describe("MasteryQuestionCard broken choice", () => {
  it("shows a skip action instead of an empty answer form", () => {
    const onSkip = vi.fn();
    const onSubmit = vi.fn();
    const { container } = render(
      <MasteryQuestionCard
        question={question}
        grade={null}
        answered={false}
        submittedAnswer=""
        onSubmit={onSubmit}
        onSkip={onSkip}
      />,
    );

    expect(screen.getByText("This question card has no options.")).toBeTruthy();
    expect(container.querySelector("textarea")).toBeNull();
    expect(screen.queryByRole("button", { name: "A" })).toBeNull();

    fireEvent.click(screen.getByText("Skip this card"));
    expect(onSkip).toHaveBeenCalledWith("q-broken");
    expect(onSubmit).not.toHaveBeenCalled();
  });
});
