import {
  isConceptQuizQuestion,
  isChoiceQuizQuestion,
  isFillInBlankQuizQuestion,
  resolveChoiceAnswerKey,
  resolveConceptAnswer,
} from "@/lib/quiz-question-type";
import type { AssessmentResult } from "@/lib/notebook-api";
import type { QuizQuestion } from "@/lib/quiz-types";

/**
 * What is known about an answer. "ungraded" is not a mistake: nobody has
 * compared a written answer with the reference yet. Stored as a mistake, a
 * good answer came back in the mistakes list and in the next quiz's plan.
 */
export type QuizVerdict = AssessmentResult;

export function isMultipleChoice(question: QuizQuestion): boolean {
  return (
    isChoiceQuizQuestion(question.question_type) &&
    !!question.options &&
    Object.keys(question.options).length > 0
  );
}

const SUPERSCRIPT_RUN = /[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ⁿ]+/g;
const CJK = /[\u3400-\u9fff]/;

/**
 * One spelling for what reads the same: "O₂", "$O_2$" and "o2。". Signs inside
 * an answer stay, so 0.5 is not 05 and 10² is not 102.
 */
function plain(value: string): string {
  return value
    .replace(SUPERSCRIPT_RUN, (run) => `^${run}`)
    .normalize("NFKC")
    .replace(/[−–—]/g, "-")
    .replace(/\\(?:text|mathrm|mathbf|ce)\s*(?=\{)/g, "")
    .replace(/\*\*|[$\\{}_`"'“”‘’「」《》\s]/g, "")
    .replace(/[.,;:!?、。]+$/, "")
    .toLowerCase();
}

/**
 * The reference, and each name it offers for the same thing: "氧气 / O₂",
 * "氧气或 O₂", "氧气（O₂）". A list such as "A；B" stays whole because it asks
 * for all of it, and so do 1/2 and m/s.
 */
function accepted(reference: string): string[] {
  const names = [reference];
  const parts = reference
    .split(/\s[/／]\s|(?<=[\u3400-\u9fff])[/／]|[/／](?=[\u3400-\u9fff])/)
    .flatMap((part) => part.split(/或者?|\s+or\s+/i));
  if (parts.every((part) => part.trim())) names.push(...parts);
  for (const name of [...names]) {
    const note = name.trim().match(/^(.+?)\s*[(（]([^()（）]+)[)）]$/);
    if (!note || !CJK.test(note[1])) continue;
    const other = note[2].replace(/^(?:或者?|即|又称|也叫|也称|简称)\s*/, "");
    names.push(note[1]);
    if (other !== note[2] || !CJK.test(other)) names.push(other);
  }
  return names.map(plain).filter(Boolean);
}

/**
 * The verdict the page can give by itself. A blank that differs from the
 * reference may be another name for the same thing, so it stays open.
 */
export function ownVerdict(question: QuizQuestion, answer: string): QuizVerdict {
  const given = answer.trim();
  const reference = question.correct_answer.trim();
  if (isMultipleChoice(question)) {
    const key = given.toUpperCase();
    const right =
      !!key &&
      (key === resolveChoiceAnswerKey(reference, question.options) ||
        key === reference.toUpperCase() ||
        key === reference.charAt(0).toUpperCase());
    return right ? "correct" : "incorrect";
  }
  if (isConceptQuizQuestion(question.question_type)) {
    return given && given.toLowerCase() === resolveConceptAnswer(reference)
      ? "correct"
      : "incorrect";
  }
  if (isFillInBlankQuizQuestion(question.question_type) && plain(given)) {
    if (accepted(reference).includes(plain(given))) return "correct";
  }
  return "ungraded";
}

/** Whether the learner or the model decides, because the page cannot. */
export function needsJudging(question: QuizQuestion): boolean {
  return !isMultipleChoice(question) && !isConceptQuizQuestion(question.question_type);
}

/** The verdict in the first line of an AI judgment, or null without one. */
export function judgedVerdict(judgment: string): QuizVerdict | null {
  const line = judgment.split("\n").find((text) => text.trim()) ?? "";
  const mark = line.match(/✅|⚠|❌/)?.[0];
  if (!mark) return null;
  return mark === "✅" ? "correct" : mark === "❌" ? "incorrect" : "partial";
}

/** The verdict stored with a question; older entries only say right or wrong. */
export function entryVerdict(entry: { result?: string; is_correct: boolean }): QuizVerdict {
  if (entry.result && entry.result in VERDICT_BADGES) return entry.result as QuizVerdict;
  return entry.is_correct ? "correct" : "incorrect";
}

/** Label (a locale key) and colour of a verdict, the same on every screen. */
export const VERDICT_BADGES: Record<QuizVerdict, { label: string; className: string }> = {
  correct: {
    label: "Correct",
    className: "bg-green-100 text-green-700 dark:bg-green-950/30 dark:text-green-400",
  },
  partial: {
    label: "Partially Correct",
    className: "bg-amber-100 text-amber-700 dark:bg-amber-950/30 dark:text-amber-400",
  },
  incorrect: {
    label: "Incorrect",
    className: "bg-red-100 text-red-700 dark:bg-red-950/30 dark:text-red-400",
  },
  ungraded: {
    label: "Not Graded",
    className: "bg-[var(--muted)] text-[var(--muted-foreground)]",
  },
  voided: {
    label: "Withdrawn",
    className: "bg-[var(--muted)] text-[var(--muted-foreground)]",
  },
};
