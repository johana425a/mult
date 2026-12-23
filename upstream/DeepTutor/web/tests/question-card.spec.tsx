import { act, render, screen, within } from "@testing-library/react";
import i18n from "i18next";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import QuestionCard from "@/components/space/question-bank/QuestionCard";
import { initI18n } from "@/i18n/init";
import type { NotebookEntry } from "@/lib/notebook-api";

/** What a saved question shows of its two answers and of its reviews (ADR 0065). */
vi.mock("next/dynamic", () => ({
  default:
    () =>
    ({ content }: { content: string }) => <div>{content}</div>,
}));

initI18n("en");

const DAY = 86400;
const NOW = 1_800_000_000;

const entry = (changes: Partial<NotebookEntry>): NotebookEntry => ({
  id: 1,
  session_id: "s",
  session_title: "Lesson",
  turn_id: "t",
  question_id: "q",
  question: "Which are enzymes?",
  question_type: "multi_choice",
  options: { A: "pepsin", B: "glucose", C: "amylase", D: "water" },
  correct_answer: "A、C",
  right_options: ["A", "C"],
  explanation: "",
  difficulty: "",
  user_answer: "AB",
  picked_options: ["A", "B"],
  source: "deep_question",
  material_id: "",
  material_title: "",
  section_id: "",
  section_title: "",
  score_trend: "new",
  result: "incorrect",
  is_correct: false,
  resolved: false,
  bookmarked: false,
  followup_session_id: "",
  created_at: NOW,
  updated_at: NOW,
  ...changes,
});

const practice = (changes: Partial<NonNullable<NotebookEntry["practice"]>>) => ({
  is_mistake: 1,
  paused: 0,
  due_at: NOW + 2 * DAY,
  review_count: 0,
  last_answer: null,
  last_rating: null,
  ...changes,
});

async function show(changes: Partial<NotebookEntry> = {}) {
  const noop = vi.fn();
  await act(async () => {
    render(
      <QuestionCard
        entry={entry(changes)}
        categories={[]}
        selected={false}
        disabled={false}
        onToggleSelected={noop}
        onToggleBookmark={noop}
        onToggleResolved={noop}
        onDelete={noop}
        onFile={vi.fn(async () => true)}
        onUnfile={vi.fn(async () => true)}
        onCreateAndFile={vi.fn(async () => true)}
      />,
    );
    // <details> reports that it is open in a task of its own.
    await new Promise(resolve => setTimeout(resolve, 0));
  });
}

/** The row of one option, by its letter. */
const option = (letter: string) => screen.getByText(`${letter}.`).parentElement!;
/** The block under a title such as "Your Answer". */
const block = (title: RegExp) => screen.getByText(title).parentElement!;

beforeEach(() => vi.spyOn(Date, "now").mockReturnValue(NOW * 1000));
afterEach(async () => {
  vi.restoreAllMocks();
  await i18n.changeLanguage("en");
});

describe("the answers", () => {
  it("marks every right option and every pick of a multiple-select question", async () => {
    await show();
    expect(option("A")).toHaveTextContent("✓ CorrectYour pick");
    expect(option("C")).toHaveTextContent("✓ Correct");
    expect(option("C")).not.toHaveTextContent("Your pick");
    expect(option("B")).toHaveTextContent("✗ Your pick");
    expect(option("D")).not.toHaveTextContent(/Correct|Your pick/);
    // The marks say it all, so the letters are not repeated below.
    expect(screen.queryByText("Reference Answer")).not.toBeInTheDocument();
  });

  it("writes out an answer that names none of the options", async () => {
    await show({
      question_type: "single_choice",
      user_answer: "none of these",
      picked_options: [],
      correct_answer: "see page 12",
      right_options: [],
    });
    expect(block(/^Your Answer/)).toHaveTextContent("none of these");
    expect(block(/^Reference Answer/)).toHaveTextContent("see page 12");
  });

  it("shows a photographed answer", async () => {
    await show({
      question_type: "written",
      options: {},
      user_answer: "",
      picked_options: [],
      right_options: [],
      correct_answer: "Induced fit",
      user_answer_images: [
        { id: "", url: "/api/attachments/s/1/a.png", filename: "answer.png", mime_type: "image/png" },
      ],
    });
    const answer = block(/^Your Answer/);
    expect(within(answer).getByAltText("answer.png")).toHaveAttribute(
      "src",
      expect.stringContaining("/api/attachments/s/1/a.png"),
    );
    expect(answer).not.toHaveTextContent("—");
  });

  it("names true and false in the interface language", async () => {
    await i18n.changeLanguage("zh");
    await show({
      question_type: "concept",
      options: {},
      user_answer: "false",
      picked_options: [],
      correct_answer: "true",
      right_options: [],
    });
    expect(block(/^你的答案/)).toHaveTextContent("错");
    expect(block(/^参考答案/)).toHaveTextContent("对");
  });

  it("shows the AI judgement, and calls the tutor's comment by its name", async () => {
    await show({
      question_type: "written",
      assessment_type: "qualitative",
      options: {},
      user_answer: "The substrate changes the site.",
      picked_options: [],
      correct_answer: "",
      right_options: [],
      explanation: "The active site is missing.",
      ai_judgment: "⚠️ Partly right",
    });
    expect(block(/^AI Judgment/)).toHaveTextContent("⚠️ Partly right");
    expect(block(/^Tutor's comment/)).toHaveTextContent("The active site is missing.");
    expect(screen.queryByText("Reference Answer")).not.toBeInTheDocument();
  });
});

describe("the reviews", () => {
  it("offers to pause a former mistake that is right now, and tells its next date", async () => {
    // Every right answer is stored as resolved; that does not stop its reviews.
    await show({ result: "correct", is_correct: true, resolved: true, practice: practice({}) });
    expect(screen.queryByText("Resolved")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Mark Resolved" })).toBeInTheDocument();
    expect(screen.getByText(/^Next review: /)).toBeInTheDocument();
  });

  it("says when a question is paused, and no date with it", async () => {
    await show({ resolved: true, practice: practice({ paused: 1 }) });
    expect(screen.getByText("Resolved")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reopen Review" })).toBeInTheDocument();
    expect(screen.queryByText(/^Next review: |^Due now$/)).not.toBeInTheDocument();
  });

  it("does not give a past day as the next review", async () => {
    await show({ practice: practice({ due_at: NOW - DAY }) });
    expect(screen.getByText("Due now")).toBeInTheDocument();
  });

  it("does not hold a withdrawn question against the learner", async () => {
    await show({ result: "voided", resolved: true, practice: practice({ is_mistake: 0 }) });
    expect(screen.getByText("Withdrawn")).toBeInTheDocument();
    expect(screen.queryByText("Incorrect")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Resolved|Reopen/ })).not.toBeInTheDocument();
    expect(option("B")).toHaveTextContent("Your pick");
  });
});
