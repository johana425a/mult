import i18n from "i18next";
import type { StreamEvent } from "@/features/chat/model/protocol";
import { readExplainCard, type MasteryExplainData } from "@/lib/mastery-explain";
import {
  collectMasteryGrades,
  readPosedQuestion,
  verdictWords,
  type MasteryGradeResult,
  type MasteryQuestion,
} from "@/lib/mastery-question";
import {
  extractQuizQuestions,
  extractStreamingQuizQuestions,
  type QuizQuestion,
} from "@/lib/quiz-types";

/**
 * Messages as they read on the page: the text and what the cards say.
 *
 * A quiz and a lesson live in cards. Beside them the text is often a single
 * line ("Here are your questions"), so a note or a file made of the text alone
 * said that it was saved and kept none of the questions.
 */

interface TranscriptMessage {
  content: string;
  capability?: string;
  events?: StreamEvent[];
}

/** Without a loaded interface (tests, the server) the key is the English text. */
function words(key: string, values: Record<string, string | number> = {}): string {
  return (
    i18n.t(key, values) ||
    key.replace(/\{\{(\w+)\}\}/g, (_match, name: string) => String(values[name] ?? ""))
  );
}

function joined(parts: (string | undefined)[], separator = "\n\n"): string {
  return parts.map((part) => part?.trim()).filter(Boolean).join(separator);
}

function list(items: string[]): string {
  return items.map((item) => `- ${item.trim().replace(/\n/g, "\n  ")}`).join("\n");
}

function choices(options: { label: string; body: string }[]): string {
  return list(options.map(({ label, body }) => `${label}. ${body}`));
}

/** The questions first and all answers after them, as on a sheet of paper. */
function quizText(questions: QuizQuestion[]): string {
  const name = (index: number) => words("Question {{n}}", { n: index + 1 });
  const answers = questions.flatMap((question, index) => {
    const picked = question.options?.[question.correct_answer];
    const answer = joined([
      picked ? `${question.correct_answer}. ${picked}` : question.correct_answer,
      question.explanation,
    ]);
    return answer ? [`**${name(index)}** ${answer}`] : [];
  });
  return joined([
    ...questions.map((question, index) =>
      joined([
        `**${name(index)}**`,
        question.question,
        choices(
          Object.entries(question.options ?? {}).map(([label, body]) => ({ label, body })),
        ),
      ]),
    ),
    ...(answers.length ? [`**${words("Answers and explanations")}**`, ...answers] : []),
  ]);
}

function gradeText(grade: MasteryGradeResult): string {
  const reference =
    !grade.correctLabel || (grade.isCorrect && !grade.note)
      ? ""
      : grade.note
        ? words("Reference answer: {{answer}}", { answer: grade.correctLabel })
        : words("Answer: {{label}}", {
            label: joined([grade.correctLabel, grade.correctBody], ". "),
          });
  return joined([
    grade.learnerAnswer && `**${words("Your answer")}** ${grade.learnerAnswer}`,
    joined([words(verdictWords(grade)), grade.note ? "" : reference], " · "),
    grade.note,
    grade.note ? reference : "",
    grade.explanation,
  ]);
}

function lessonQuestionText(
  question: MasteryQuestion,
  grade: MasteryGradeResult | undefined,
): string {
  return joined([
    // The card holds this lesson back until the question is answered.
    question.teachingAfter && !grade ? "" : question.teachingText,
    question.leadIn,
    `**${words("Question")}**`,
    question.prompt,
    choices(question.options),
    grade && gradeText(grade),
  ]);
}

function explainText({ teachingText, prompt, focus, feedback }: MasteryExplainData): string {
  return joined([
    teachingText,
    feedback?.summary,
    feedback?.correctAnswer &&
      `**${words("Correct answer")}**\n\n${feedback.correctAnswer}`,
    feedback?.reasoningSteps?.length
      ? `**${words("Reasoning steps")}**\n\n${list(feedback.reasoningSteps)}`
      : "",
    feedback?.missing?.length
      ? `**${words("guidedLearning.missing")}**\n\n${list(feedback.missing)}`
      : "",
    prompt,
    list(focus),
  ]);
}

function cardTexts(
  message: TranscriptMessage,
  grades: Map<string, MasteryGradeResult>,
): string[] {
  const events = message.events ?? [];
  const result = events.find((event) => event.type === "result");
  const quiz =
    message.capability === "deep_question"
      ? result
        ? extractQuizQuestions(result.metadata)
        : extractStreamingQuizQuestions(events)
      : null;
  // A question that was asked again in the same message stands there once.
  const lesson = new Map<string, string>();
  events.forEach((event, index) => {
    const posed = readPosedQuestion(event);
    if (posed) {
      lesson.set(
        posed.questionId,
        lessonQuestionText(posed, grades.get(posed.questionId)),
      );
      return;
    }
    const explain = readExplainCard(event);
    if (explain) lesson.set(`explain-${index}`, explainText(explain));
  });
  return [quiz?.length ? quizText(quiz) : "", ...lesson.values()].filter(Boolean);
}

const withCards = new WeakMap<StreamEvent[], boolean>();

/** Whether a message says something in a card; asked for every row that is drawn. */
export function saysSomethingInCards(message: TranscriptMessage): boolean {
  if (!message.events?.length) return false;
  let found = withCards.get(message.events);
  if (found === undefined) {
    found = cardTexts(message, new Map()).length > 0;
    withCards.set(message.events, found);
  }
  return found;
}

/** The text of every message, with its cards. */
export function messageTranscripts(messages: TranscriptMessage[]): string[] {
  const grades = collectMasteryGrades(messages);
  return messages.map((message) => {
    const cards = cardTexts(message, grades);
    return cards.length ? joined([message.content, ...cards]) : message.content;
  });
}
