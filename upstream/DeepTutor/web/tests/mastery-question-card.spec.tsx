import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { MasteryQuestionCard } from "@/components/chat/home/MasteryQuestionCard";
import { initI18n } from "@/i18n/init";
import type { MasteryQuestion } from "@/lib/mastery-question";

initI18n("en");

const question = (overrides: Partial<MasteryQuestion> = {}): MasteryQuestion => ({
  questionId: "q-free",
  prompt: "Explain the difference between precision and recall.",
  questionType: "short",
  objectiveName: "Evaluation metrics",
  difficulty: "medium",
  attempt: 1,
  options: [],
  allowFreeText: true,
  leadIn: "",
  leadInVersion: 0,
  teachingText: "",
  sourceFooter: "",
  glossaryWarnings: [],
  glossaryScope: "",
  ...overrides,
});

describe("MasteryQuestionCard", () => {
  it("shows original evidence and assisted meaning without exposing a reference key", () => {
    render(<MasteryQuestionCard question={question({ visual: { task: "identification", answerCues: "visible", keyStatus: "unverified", hintsUsed: 1, sources: [{ imageUrl: "/api/knowledge-bases/kb/visual-assets/known", url: "/api/knowledge-bases/kb/files/book.pdf#page=4", sourcePath: "book.pdf", page: 4 }] } })} grade={null} answered={false} submittedAnswer="" onSubmit={() => true} />);
    expect(screen.getByRole("img", { name: "Original source evidence" })).toHaveAttribute("src", "/api/knowledge-bases/kb/visual-assets/known");
    expect(screen.getByText("Guided visual practice — this does not demonstrate independent mastery.")).toBeInTheDocument();
    expect(screen.getByText("The reference key is uncertain. This practice will remain ungraded.")).toBeInTheDocument();
    fireEvent.error(screen.getByRole("img"));
    expect(screen.getByRole("alert")).toHaveTextContent("The source image is unavailable");
  });
  it("keeps uncertain grades neutral and sends a source-review challenge", async () => {
    const user = userEvent.setup();
    const onChallenge = vi.fn(() => true);
    render(<MasteryQuestionCard question={question()} grade={{ questionId: "q-free", isCorrect: false, result: "ungraded", learnerAnswer: "ambiguous", correctLabel: "", correctBody: "", explanation: "Source evidence needs clarification." }} answered submittedAnswer="" onSubmit={() => true} onChallenge={onChallenge} />);
    expect(screen.getByText("Ungraded — mastery unchanged")).toBeInTheDocument();
    expect(screen.queryByText("Not quite")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Review or challenge this assessment" }));
    expect(onChallenge).toHaveBeenCalledWith("q-free");
  });
  it("holds a lesson back until the question is answered", () => {
    const lesson = "Precision counts false positives.";
    const ask = question({ teachingText: lesson, teachingAfter: true, sourceFooter: "- book.md" });
    const props = { question: ask, answered: false, submittedAnswer: "", onSubmit: () => true };
    const { rerender } = render(<MasteryQuestionCard {...props} grade={null} />);
    expect(screen.queryByText(lesson)).toBeNull();
    expect(screen.queryByText(/Source notes/)).toBeNull();
    const grade = { questionId: "q-free", isCorrect: true, learnerAnswer: "", correctLabel: "", correctBody: "", explanation: "" };
    rerender(<MasteryQuestionCard {...props} grade={grade} answered />);
    expect(screen.getByText(lesson)).toBeInTheDocument();
    rerender(<MasteryQuestionCard {...props} question={{ ...ask, teachingAfter: false }} grade={null} />);
    expect(screen.getByText(lesson)).toBeInTheDocument();
  });
  it("lists the passages of a lesson, and says plainly when there are none", () => {
    const props = { grade: null, answered: false, submittedAnswer: "", onSubmit: () => true };
    const lesson = { teachingText: "Precision counts false positives." };
    const { rerender } = render(
      <MasteryQuestionCard {...props} question={question({ ...lesson, sourceFooter: "- book.pdf · page 4\n- notes.md\n(Matched by wording.)" })} />,
    );
    expect(screen.getByText("Source notes (2)")).toBeInTheDocument();
    rerender(<MasteryQuestionCard {...props} question={question({ ...lesson, sourceFooter: "No passage of your materials matches this lesson." })} />);
    expect(screen.queryByText(/Source notes/)).toBeNull();
    expect(screen.getByText("No passage of your materials matches this lesson.")).toBeVisible();
  });
  it("does not call a question a review when the tutor wrote no lead-in", () => {
    const props = { grade: null, answered: false, submittedAnswer: "", onSubmit: () => true };
    const { rerender } = render(<MasteryQuestionCard {...props} question={question({ leadInVersion: 1 })} />);
    expect(screen.getByText("Here is a question for you.")).toBeVisible();
    expect(screen.queryByText(/review this one/)).toBeNull();
    rerender(<MasteryQuestionCard {...props} question={question({ leadInVersion: 1, leadIn: "Now the harder half." })} />);
    expect(screen.getByText("Now the harder half.")).toBeVisible();
    expect(screen.queryByText("Here is a question for you.")).toBeNull();
  });
  it("tells why a written answer got its verdict and what the reference says", () => {
    const props = { question: question({ questionType: "open" }), answered: true, submittedAnswer: "", onSubmit: () => true };
    const grade = {
      questionId: "q-free", isCorrect: false, result: "partial", learnerAnswer: "It is about hits.",
      correctLabel: "Precision looks at what was found, recall at what there was to find.", correctBody: "",
      explanation: "", note: "You are right about the hits, but you did not say what recall counts.",
    };
    const { rerender } = render(<MasteryQuestionCard {...props} grade={grade} />);
    expect(screen.getByText("Partly right")).toBeInTheDocument();
    expect(screen.queryByText("Not quite")).toBeNull();
    expect(screen.getByText(grade.note)).toBeInTheDocument();
    expect(screen.getByText(/^Reference answer: Precision looks/)).toBeInTheDocument();
    expect(screen.queryByText(/^Answer: /)).toBeNull();
    // The reference stays readable beside a right answer in other words.
    rerender(<MasteryQuestionCard {...props} grade={{ ...grade, isCorrect: true, result: "correct" }} />);
    expect(screen.getByText("Correct")).toBeInTheDocument();
    expect(screen.getByText(/^Reference answer: Precision looks/)).toBeInTheDocument();
  });
  it("says when a correct answer does not count", () => {
    const grade = { questionId: "q-free", isCorrect: true, learnerAnswer: "", correctLabel: "", correctBody: "", explanation: "" };
    const props = { question: question(), answered: true, submittedAnswer: "", onSubmit: () => true };
    const { rerender } = render(<MasteryQuestionCard {...props} grade={grade} />);
    expect(screen.queryByText(/does not count towards mastery/)).toBeNull();
    rerender(<MasteryQuestionCard {...props} grade={{ ...grade, independent: false }} />);
    expect(screen.getByText(/does not count towards mastery/)).toBeInTheDocument();
  });
  it("enables submit from a free-text-only question", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn(() => true);
    render(
      <MasteryQuestionCard
        question={question()}
        grade={null}
        answered={false}
        submittedAnswer=""
        onSubmit={onSubmit}
      />,
    );

    const submit = screen.getByRole("button", { name: "Submit" });
    expect(submit).toBeDisabled();

    await user.type(screen.getByRole("textbox"), "Precision measures exactness");
    expect(submit).toBeEnabled();

    await user.click(submit);
    expect(onSubmit).toHaveBeenCalledWith({
      text: "Precision measures exactness",
      answers: [
        {
          questionId: "q-free",
          text: "Precision measures exactness",
        },
      ],
    });
  });

  it("keeps explicit free text working alongside choices", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn(() => true);
    render(
      <MasteryQuestionCard
        question={question({
          questionId: "q-choice",
          options: [{ label: "A", body: "Precision measures exactness" }],
        })}
        grade={null}
        answered={false}
        submittedAnswer=""
        onSubmit={onSubmit}
      />,
    );

    await user.click(screen.getByRole("button", { name: /Answer in my own words/ }));
    await user.type(screen.getByRole("textbox"), "They answer different errors");
    await user.click(screen.getByRole("button", { name: "Submit" }));

    expect(onSubmit).toHaveBeenCalledWith({
      text: "They answer different errors",
      answers: [
        {
          questionId: "q-choice",
          text: "They answer different errors",
        },
      ],
    });
  });

  const choice = question({
    questionId: "q-lesson",
    teachingText: "Glycolysis happens in the cytosol.",
    options: [
      { label: "A", body: "Cytosol" },
      { label: "B", body: "Mitochondrial matrix" },
    ],
  });
  const verdict = {
    questionId: "q-lesson",
    isCorrect: false,
    result: "graded" as const,
    learnerAnswer: "B",
    correctLabel: "A",
    correctBody: "Cytosol",
    explanation: "It needs no mitochondrion.",
  };

  it("keeps the lesson, the question and its options on screen after grading", () => {
    const props = { question: choice, submittedAnswer: "", onSubmit: () => true };
    const { rerender } = render(<MasteryQuestionCard {...props} grade={null} answered={false} />);
    expect(screen.getByText("Glycolysis happens in the cytosol.")).toBeVisible();

    rerender(<MasteryQuestionCard {...props} grade={verdict} answered submittedAnswer="B" />);
    expect(screen.getAllByText("Glycolysis happens in the cytosol.")).toHaveLength(1);
    expect(screen.getByText(choice.prompt).closest(".hidden")).toBeNull();
    expect(screen.getByText("Mitochondrial matrix").closest(".hidden")).toBeNull();
    expect(screen.getByText("It needs no mitochondrion.")).toBeVisible();
  });

  it("closes a question that a newer one replaced", () => {
    render(<MasteryQuestionCard question={choice} grade={null} answered={false} replaced submittedAnswer="" onSubmit={() => true} />);
    expect(screen.getByText("A newer question replaced this one. No attempt was recorded.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Submit" })).toBeNull();
  });
});

describe("answering without the mouse, and knowing how the last answer did", () => {
  const choice = question({
    questionId: "q-next",
    questionType: "choice",
    options: [
      { label: "A", body: "Cytosol" },
      { label: "B", body: "Mitochondrial matrix" },
    ],
  });
  const wrong = {
    questionId: "q-last",
    isCorrect: false,
    learnerAnswer: "A",
    correctLabel: "B",
    correctBody: "",
    explanation: "",
  };

  it("takes Enter on the option already picked as the answer", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn(() => true);
    render(<MasteryQuestionCard question={choice} grade={null} answered={false} submittedAnswer="" onSubmit={onSubmit} />);
    await user.tab();
    await user.keyboard("{Enter}");
    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByText("Enter submits it too.")).toBeVisible();
    await user.keyboard("{Enter}");
    expect(onSubmit).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ text: "A" }));
  });

  it("takes Ctrl+Enter in the text field, and leaves Enter to new lines and input methods", async () => {
    const onSubmit = vi.fn(() => true);
    render(<MasteryQuestionCard question={question()} grade={null} answered={false} submittedAnswer="" onSubmit={onSubmit} />);
    const field = screen.getByRole("textbox");
    fireEvent.change(field, { target: { value: "Precision counts false positives." } });
    expect(fireEvent.keyDown(field, { key: "Enter" })).toBe(true);
    fireEvent.keyDown(field, { key: "Enter", ctrlKey: true, isComposing: true });
    expect(onSubmit).not.toHaveBeenCalled();
    fireEvent.keyDown(field, { key: "Enter", ctrlKey: true });
    expect(onSubmit).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ text: "Precision counts false positives." }),
    );
  });

  it("says on the new question how the last one was judged, and leads back to it", async () => {
    const user = userEvent.setup();
    const show = vi.fn();
    const props = { grade: null, submittedAnswer: "", onSubmit: () => true };
    const { rerender } = render(
      <>
        <MasteryQuestionCard {...props} question={question({ questionId: "q-last" })} grade={wrong} answered />
        <MasteryQuestionCard {...props} question={choice} answered={false} previous={wrong} />
      </>,
    );
    document.querySelector('[data-mastery-question-id="q-last"]')!.scrollIntoView = show;
    const line = screen.getByText("Your last answer").parentElement!;
    expect(line).toHaveTextContent("Not quite");
    expect(line).toHaveTextContent("Answer: B");
    await user.click(screen.getByRole("button", { name: "Look at it again" }));
    expect(show).toHaveBeenCalledOnce();

    // Once this question has its own verdict, the older one is old news.
    rerender(<MasteryQuestionCard {...props} question={choice} answered previous={wrong} grade={{ ...wrong, questionId: "q-next" }} />);
    expect(screen.queryByText("Your last answer")).toBeNull();
  });

  it("names no answer key where the last answer was judged in words", () => {
    render(<MasteryQuestionCard question={choice} grade={null} answered={false} submittedAnswer="" onSubmit={() => true}
      previous={{ ...wrong, result: "partial", note: "You left out the table.", correctLabel: "It lists two columns of the employees table." }} />);
    const line = screen.getByText("Your last answer").parentElement!;
    expect(line).toHaveTextContent("Partly right");
    expect(line).not.toHaveTextContent("employees table");
  });
});
