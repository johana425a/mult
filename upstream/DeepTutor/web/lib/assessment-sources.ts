import type { AssessmentSource } from "@/lib/notebook-api";

/**
 * Where a saved question was answered, as the learner reads it.
 *
 * One list for the question bank, its filter and the practice statistics. The
 * service adds sources over time (`deeptutor/core/assessment.py`), and a source
 * without a name here shows as unknown.
 */
export const ASSESSMENT_SOURCE_LABELS: Record<AssessmentSource, string> = {
  deep_question: "Deep Question",
  mastery_path: "Mastery Path",
  classroom: "Interactive Classroom",
  immersive_reading: "Immersive Reading",
  book: "Book",
  partner_chat: "Partner Chat",
  practice_review: "Review_learning",
  import: "Imported",
};

/** The sources a learner can filter by; a review is an answer, not an origin. */
export const FILTERABLE_SOURCES = (
  Object.keys(ASSESSMENT_SOURCE_LABELS) as AssessmentSource[]
).filter((source) => source !== "practice_review");
