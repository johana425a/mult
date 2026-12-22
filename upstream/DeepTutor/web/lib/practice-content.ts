/** Older generated stems sometimes put a fenced block directly after prose. */
export function practiceMarkdown(content: string): string {
  return content.replace(/([^\n])(```[\w+-]*[ \t]*\r?\n)/g, "$1\n\n$2");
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

/** The reference answer with the wording of the options its letters stand for. */
export function practiceAnswerText(
  entry: { question_type?: string; correct_answer?: string; options?: Record<string, string> | null },
  t: (key: string) => string,
): string {
  const answer = entry.correct_answer || "";
  const options = entry.options || {};
  const keys = answer.split(",").map(key => key.trim());
  if (!answer || keys.some(key => !options[key])) return answer;
  return keys
    .map(key => `**${key}** ${practiceOptionText(entry.question_type, options[key], t)}`)
    .join("\n\n");
}
