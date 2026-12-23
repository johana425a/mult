// DeepSteam 2026-12-22 (ADR 0021): a generated classroom ends with a closing
// quiz of 3 to 5 questions, unless the learner wants it otherwise. Its answers
// count in the learner's record.
import type { ClosingQuizWish, SceneOutline } from '@openmaic/generation';

export const LESSON_CHECK_MIN_QUESTIONS = 3;
export const LESSON_CHECK_MAX_QUESTIONS = 5;
/** Of a number that the learner named. One reply of the model holds this many. */
const MOST_ASKED_QUESTIONS = 20;
const DEFAULT_QUESTIONS = 4;
const MAX_KEY_POINTS = 8;

const guidance = (kinds: string) =>
  'This is the closing quiz of the whole lesson. Cover the most important points taught across all scenes. ' +
  `${kinds} must list the scoring points one per line, ` +
  'each with its share of the points, written as a marking scheme an examiner would use. ' +
  'Every question must be answerable from what the lesson taught.';

/** Guidance the quiz writer reads for the closing quiz. */
export const LESSON_CHECK_GUIDANCE = guidance(
  'Include at least one short_answer question. Its commentPrompt',
);
const ASKED_GUIDANCE = guidance(
  'The learner asked for this number and these kinds of questions: write exactly these and no others. ' +
    'The commentPrompt of a short_answer question',
);

function lessonCheckTitle(languageDirective: string): string {
  const language = languageDirective.toLowerCase();
  if (/chinese|中文|zh/.test(language)) return '课后小测';
  if (/japanese|日本語|\bja\b/.test(language)) return 'まとめの小テスト';
  return 'Lesson check';
}

function questionsBetween(least: number, most: number, count: number | undefined): number {
  const value = Number.isFinite(count) ? Math.round(count as number) : DEFAULT_QUESTIONS;
  return Math.min(most, Math.max(least, value));
}

type QuestionKind = 'single' | 'multiple' | 'text';

function questionKinds(types: string[] | undefined, asked: boolean): QuestionKind[] {
  // The page of questions calls a written answer "short_answer", and so do some plans.
  const allowed = (types ?? [])
    .map((type) => (type === 'short_answer' ? 'text' : type))
    .filter(
      (type): type is QuestionKind => type === 'single' || type === 'multiple' || type === 'text',
    );
  const result = allowed.length ? [...new Set(allowed)] : (['single'] as QuestionKind[]);
  return asked || result.includes('text') ? result : [...result, 'text'];
}

/** True when this outline is the closing quiz that `ensureLessonCheck` guarantees. */
export function isLessonCheck(outlines: readonly SceneOutline[], index: number): boolean {
  return index === outlines.length - 1 && outlines[index]?.type === 'quiz';
}

/**
 * Return outlines whose last scene is a closing quiz of 3 to 5 questions with
 * at least one short answer. A final quiz the model already planned is kept
 * and adjusted; otherwise one is appended covering the lesson's key points.
 *
 * The learner's wish goes first: whoever refuses a quiz gets none, and a number
 * or kind of questions that was asked for stays as it is. A quiz put into a
 * lesson against the request was struck out again by the second reader, and an
 * empty page was left of it.
 */
export function ensureLessonCheck(
  outlines: readonly SceneOutline[],
  languageDirective: string,
  makeId: () => string,
  wish?: ClosingQuizWish,
): SceneOutline[] {
  if (wish === 'refused') {
    const pages = outlines.filter((outline) => outline.type !== 'quiz');
    if (pages.length) return pages.map((outline, index) => ({ ...outline, order: index + 1 }));
  }
  if (!outlines.length) return [...outlines];
  const last = outlines[outlines.length - 1];
  const asked = wish === 'asked' && last.type === 'quiz';
  const words = asked ? ASKED_GUIDANCE : LESSON_CHECK_GUIDANCE;
  const describe = (description: string | undefined) =>
    description?.includes(words) ? description : `${description ? `${description}\n` : ''}${words}`;
  if (last.type === 'quiz') {
    const [least, most] = asked
      ? [1, MOST_ASKED_QUESTIONS]
      : [LESSON_CHECK_MIN_QUESTIONS, LESSON_CHECK_MAX_QUESTIONS];
    return [
      ...outlines.slice(0, -1),
      {
        ...last,
        description: describe(last.description),
        quizConfig: {
          questionCount: questionsBetween(least, most, last.quizConfig?.questionCount),
          difficulty: last.quizConfig?.difficulty ?? 'medium',
          questionTypes: questionKinds(last.quizConfig?.questionTypes, asked),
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
