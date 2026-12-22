import type { NotebookEntry } from "@/lib/notebook-api";
import { truthWord } from "@/lib/question-bank-answers";

/** Older generated stems sometimes put a fenced block directly after prose. */
export function practiceMarkdown(content: string): string {
  return content.replace(/([^\n])(```[\w+-]*[ \t]*\r?\n)/g, "$1\n\n$2");
}

/** An answer in code keeps its lines and indentation. */
export function answerMarkdown(questionType: string | undefined, content: string): string {
  return questionType === "coding" && !content.trimStart().startsWith("```")
    ? `\`\`\`python\n${content}\n\`\`\``
    : content;
}

/**
 * The text of one option. True/false questions carry the fixed English words
 * True and False, which have to follow the interface language.
 */
export function practiceOptionText(
  questionType: string | undefined,
  text: string,
  t: (key: string) => string,
): string {
  return questionType === "true_false" && /^(True|False)$/.test(text) ? t(text) : text;
}

type AnsweredQuestion = Partial<
  Pick<NotebookEntry, "question_type" | "correct_answer" | "options" | "right_options">
>;

/** The options behind *keys* with their wording, or an empty text without any. */
export function practiceOptionList(
  entry: AnsweredQuestion,
  keys: readonly string[],
  t: (key: string) => string,
): string {
  const options = entry.options || {};
  return keys
    .filter(key => key in options)
    .map(key => `**${key}** ${practiceOptionText(entry.question_type, options[key], t)}`)
    .join("\n\n");
}

/** An answer as the learner reads it: option wording, "对"/"错", or the text itself. */
export function practiceAnswer(
  entry: AnsweredQuestion,
  answer: string,
  keys: readonly string[],
  t: (key: string) => string,
): string {
  const truth = truthWord(entry.question_type, answer);
  return practiceOptionList(entry, keys, t) || (truth ? t(truth) : answer);
}

/** The reference answer with the wording of the options its letters stand for. */
export function practiceAnswerText(
  entry: AnsweredQuestion,
  t: (key: string) => string,
): string {
  const text = practiceAnswer(entry, entry.correct_answer || "", entry.right_options || [], t);
  return text && answerMarkdown(entry.question_type, text);
}
