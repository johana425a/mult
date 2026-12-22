/** What the tutor is doing now, in the reader's language. The server's own
 *  `intent` is Chinese, because the model reads it. */
export const STEP_LABELS: Record<string, string> = {
  diagnostic: "mastery.step.diagnostic",
  review_due: "mastery.step.review_due",
  study_explain: "mastery.step.study_explain",
  study_quiz: "mastery.step.study_quiz",
  variant_practice: "mastery.step.variant_practice",
  wrong_reteach: "mastery.step.wrong_reteach",
  micro_drill: "mastery.step.micro_drill",
  study_restate: "mastery.step.study_restate",
  chapter_test: "mastery.step.chapter_test",
  assess: "mastery.step.assess",
  module_summary: "mastery.step.module_summary",
  next_module: "mastery.step.next_module",
};

export function stepLabel(stateId: string | undefined, t: (key: string) => string): string {
  const key = STEP_LABELS[stateId ?? ""];
  return key ? t(key) : "";
}
