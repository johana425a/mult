import type { NotebookEntry } from "@/lib/notebook-api";

/** Question types where more than one option can be right. */
const MULTIPLE_CHOICE = new Set(["multi_choice", "multiple_select"]);
const TRUE_FALSE = new Set(["concept", "true_false"]);

/**
 * Which options the saved answers name is read by the server, with the same
 * rules that grade a practice answer (ADR 0065). The page only shows it, so a
 * card cannot mark another option than the one that was graded.
 */
export type AnswerMarks = Pick<
  NotebookEntry,
  "right_options" | "picked_options" | "result" | "is_correct"
>;

export type OptionMark = {
  right: boolean;
  picked: boolean;
  /** Chosen although it is not right. */
  wrong: boolean;
};

export function optionMark(entry: AnswerMarks, key: string): OptionMark {
  const known = entry.right_options ?? [];
  const right = known.includes(key);
  const picked = (entry.picked_options ?? []).includes(key);
  // Without a readable key only the stored verdict can say that a pick is wrong.
  const wrong = picked && !right && (known.length > 0 || entry.result === "incorrect");
  return { right, picked, wrong };
}

export function takesSeveralOptions(
  entry: Pick<NotebookEntry, "question_type" | "right_options">,
): boolean {
  return MULTIPLE_CHOICE.has(entry.question_type) || (entry.right_options?.length ?? 0) > 1;
}

/** "True" or "False" for an answer to a true/false question without options. */
export function truthWord(
  questionType: string | undefined,
  answer: string | undefined,
): "True" | "False" | null {
  if (!TRUE_FALSE.has(questionType ?? "")) return null;
  const word = (answer ?? "").trim().toLowerCase();
  if (["true", "t", "yes", "对", "正确"].includes(word)) return "True";
  if (["false", "f", "no", "错", "错误"].includes(word)) return "False";
  return null;
}

/**
 * Taken out of the reviews by the learner. "Resolved" is also set on every
 * right answer, so by itself it means that only for a question that is wrong.
 */
export function isPaused(
  entry: Pick<NotebookEntry, "resolved" | "is_correct" | "practice">,
): boolean {
  return Boolean(entry.practice?.paused) || (entry.resolved && !entry.is_correct);
}
