// DeepSteam 2026-12-22 (ADR 0021): every generated classroom ends with a
// closing quiz of 3 to 5 questions. Its answers count in the learner's record.
import type { SceneOutline } from '@openmaic/generation';

export const LESSON_CHECK_MIN_QUESTIONS = 3;
export const LESSON_CHECK_MAX_QUESTIONS = 5;
const DEFAULT_QUESTIONS = 4;
const MAX_KEY_POINTS = 8;

/** Guidance the quiz writer reads for the closing quiz. */
export const LESSON_CHECK_GUIDANCE =
  'This is the closing quiz of the whole lesson. Cover the most important points taught across all scenes. ' +
  'Include at least one short_answer question. Its commentPrompt must list the scoring points one per line, ' +
  'each with its share of the points, written as a marking scheme an examiner would use. ' +
  'Every question must be answerable from what the lesson taught.';

function lessonCheckTitle(languageDirective: string): string {
  const language = languageDirective.toLowerCase();
  if (/chinese|中文|zh/.test(language)) return '课后小测';
  if (/japanese|日本語|\bja\b/.test(language)) return 'まとめの小テスト';
  return 'Lesson check';
}

function clampQuestions(count: number | undefined): number {
  const value = Number.isFinite(count) ? Math.round(count as number) : DEFAULT_QUESTIONS;
  return Math.min(LESSON_CHECK_MAX_QUESTIONS, Math.max(LESSON_CHECK_MIN_QUESTIONS, value));
}

function withShortAnswer(types: string[] | undefined): ('single' | 'multiple' | 'text')[] {
  const allowed = (types ?? []).filter(
    (type): type is 'single' | 'multiple' | 'text' =>
      type === 'single' || type === 'multiple' || type === 'text',
  );
  const result = allowed.length
    ? [...new Set(allowed)]
    : (['single'] as ('single' | 'multiple' | 'text')[]);
  return result.includes('text') ? result : [...result, 'text'];
}

/** True when this outline is the closing quiz that `ensureLessonCheck` guarantees. */
export function isLessonCheck(outlines: readonly SceneOutline[], index: number): boolean {
  return index === outlines.length - 1 && outlines[index]?.type === 'quiz';
}

/**
 * Return outlines whose last scene is a closing quiz of 3 to 5 questions with
 * at least one short answer. A final quiz the model already planned is kept
 * and adjusted; otherwise one is appended covering the lesson's key points.
 */
export function ensureLessonCheck(
  outlines: readonly SceneOutline[],
  languageDirective: string,
  makeId: () => string,
): SceneOutline[] {
  if (!outlines.length) return [...outlines];
  const last = outlines[outlines.length - 1];
  const describe = (description: string | undefined) =>
    description?.includes(LESSON_CHECK_GUIDANCE)
      ? description
      : `${description ? `${description}\n` : ''}${LESSON_CHECK_GUIDANCE}`;
  if (last.type === 'quiz') {
    return [
      ...outlines.slice(0, -1),
      {
        ...last,
        description: describe(last.description),
        quizConfig: {
          questionCount: clampQuestions(last.quizConfig?.questionCount),
          difficulty: last.quizConfig?.difficulty ?? 'medium',
          questionTypes: withShortAnswer(last.quizConfig?.questionTypes),
        },
      },
    ];
  }
  const keyPoints = [
    ...new Set(outlines.flatMap((outline) => outline.keyPoints ?? []).filter(Boolean)),
  ].slice(0, MAX_KEY_POINTS);
  return [
    ...outlines,
    {
      id: makeId(),
      type: 'quiz',
      title: lessonCheckTitle(languageDirective),
      description: describe(undefined),
      keyPoints,
      order: outlines.length + 1,
      ...(last.languageNote !== undefined && { languageNote: last.languageNote }),
      quizConfig: {
        questionCount: DEFAULT_QUESTIONS,
        difficulty: 'medium',
        questionTypes: ['single', 'multiple', 'text'],
      },
    },
  ];
}
