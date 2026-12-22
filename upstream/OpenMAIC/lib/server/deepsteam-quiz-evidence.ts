// DeepSteam 2026-12-22 (ADR 0021): graded classroom quiz answers become
// evidence in the learner's record. Question text and the answer key come
// from the saved classroom, never from the browser; choice answers are graded
// again here against that key. Only a short answer's score comes from the
// browser, because it was graded by the classroom grader against the
// question's scoring points.
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import type { QuizQuestion } from '@/lib/types/stage';
import {
  gradeChoiceQuestions,
  isShortAnswer,
  resolveAnswerKeyToValue,
  toArray,
} from '@/lib/quiz/grading';
import type { PersistedClassroomData } from '@/lib/server/classroom-storage';

export interface QuizEvidenceSubmission {
  classroomId: string;
  sceneId: string;
  attemptId: string;
  answers: Record<string, string | string[]>;
  results: { questionId: string; earned: number; aiComment?: string }[];
  answeredAt?: number;
}

export interface EvidenceAnswer {
  scene_id: string;
  scene_title: string;
  attempt_id: string;
  question_id: string;
  question_type: 'single' | 'multiple' | 'short_answer';
  question: string;
  options: Record<string, string>;
  correct_answer: string;
  analysis: string;
  user_answer: string;
  earned: number;
  points: number;
  comment: string;
  answered_at: number;
  final_check: boolean;
}

export interface EvidenceReport {
  classroom_id: string;
  lesson_title: string;
  answers: EvidenceAnswer[];
}

export class EvidenceRejected extends Error {}

const ID = /^[A-Za-z0-9_-]{1,100}$/;
const TEXT_LIMIT = 30000;

/** Validate the browser's report shape; never trust it further than this. */
export function parseSubmission(value: unknown): QuizEvidenceSubmission {
  const body = value as Partial<QuizEvidenceSubmission> | null;
  if (!body || typeof body !== 'object') throw new EvidenceRejected('invalid_report');
  const { classroomId, sceneId, attemptId, answers, results } = body;
  if (typeof classroomId !== 'string' || !ID.test(classroomId))
    throw new EvidenceRejected('invalid_classroom');
  if (typeof sceneId !== 'string' || !sceneId || sceneId.length > 100)
    throw new EvidenceRejected('invalid_scene');
  if (typeof attemptId !== 'string' || !attemptId || attemptId.length > 200)
    throw new EvidenceRejected('invalid_attempt');
  if (!answers || typeof answers !== 'object' || Array.isArray(answers))
    throw new EvidenceRejected('invalid_answers');
  const cleanAnswers: Record<string, string | string[]> = {};
  for (const [id, answer] of Object.entries(answers).slice(0, 20)) {
    if (typeof answer === 'string') cleanAnswers[id] = answer.slice(0, TEXT_LIMIT);
    else if (Array.isArray(answer))
      cleanAnswers[id] = answer.filter((item) => typeof item === 'string').slice(0, 12);
  }
  const cleanResults = (Array.isArray(results) ? results : [])
    .slice(0, 20)
    .flatMap((result) =>
      result && typeof result.questionId === 'string' && Number.isFinite(result.earned)
        ? [
            {
              questionId: result.questionId,
              earned: Number(result.earned),
              aiComment:
                typeof result.aiComment === 'string' ? result.aiComment.slice(0, 4000) : undefined,
            },
          ]
        : [],
    );
  const answeredAt = Number.isFinite(body.answeredAt) ? Number(body.answeredAt) : undefined;
  return {
    classroomId,
    sceneId,
    attemptId,
    answers: cleanAnswers,
    results: cleanResults,
    answeredAt,
  };
}

function optionMap(question: QuizQuestion): Record<string, string> {
  return Object.fromEntries(
    (question.options ?? []).map((option) =>
      typeof option === 'string' ? [option, option] : [option.value, option.label],
    ),
  );
}

/** One record per answered question of the reported scene. */
export function buildEvidence(
  classroom: PersistedClassroomData,
  submission: QuizEvidenceSubmission,
  now = Date.now() / 1000,
): EvidenceReport {
  const index = classroom.scenes.findIndex((scene) => scene.id === submission.sceneId);
  const scene = classroom.scenes[index];
  if (!scene || scene.content?.type !== 'quiz') throw new EvidenceRejected('unknown_quiz');
  const questions = scene.content.questions as QuizQuestion[];
  const finalCheck = index === classroom.scenes.length - 1;
  const choiceResults = new Map(
    gradeChoiceQuestions(questions, submission.answers).map((result) => [
      result.questionId,
      result,
    ]),
  );
  const shortResults = new Map(submission.results.map((result) => [result.questionId, result]));
  const answers: EvidenceAnswer[] = [];
  for (const question of questions) {
    const given = toArray(submission.answers[question.id]).filter((item) => item.trim());
    if (!given.length) continue;
    const points = question.points && question.points > 0 ? question.points : 1;
    let earned: number;
    let comment = '';
    if (isShortAnswer(question)) {
      const graded = shortResults.get(question.id);
      if (!graded) continue; // Ungraded short answers are not evidence.
      earned = Math.max(0, Math.min(points, graded.earned));
      comment = graded.aiComment ?? '';
    } else {
      earned = choiceResults.get(question.id)?.earned ?? 0;
    }
    answers.push({
      scene_id: scene.id,
      scene_title: String(scene.title ?? '').slice(0, 200),
      attempt_id: submission.attemptId,
      question_id: question.id,
      question_type: question.type,
      question: String(question.question ?? '').slice(0, 12000),
      options: optionMap(question),
      correct_answer: toArray(question.answer)
        .map((value) => resolveAnswerKeyToValue(question, value))
        .join(','),
      analysis: String(question.analysis ?? '').slice(0, 12000),
      user_answer: given.join(','),
      earned,
      points,
      comment,
      answered_at: submission.answeredAt ?? now,
      final_check: finalCheck,
    });
  }
  return {
    classroom_id: classroom.id,
    lesson_title: String(classroom.stage?.name ?? '').slice(0, 200),
    answers,
  };
}

async function controlToken(): Promise<string | null> {
  const tokenPath =
    process.env.DEEPSTEAM_HARNESS_TOKEN_FILE ||
    (process.env.DEEPSTEAM_STATE_ROOT
      ? path.join(process.env.DEEPSTEAM_STATE_ROOT, 'runtime', 'harness-state', 'control-token')
      : undefined);
  if (!tokenPath) return null;
  const token = (await readFile(tokenPath, 'utf8').catch(() => '')).trim();
  return token && token.length <= 8192 && !/[\r\n]/.test(token) ? token : null;
}

export type ForwardOutcome = 'recorded' | 'standalone' | 'rejected' | 'unavailable';

/** Send to the DeepSteam portal with the installation's service token. */
export async function forwardEvidence(
  report: EvidenceReport,
  deps: { fetch?: typeof fetch; token?: () => Promise<string | null> } = {},
): Promise<ForwardOutcome> {
  const token = await (deps.token ?? controlToken)();
  if (!token) return 'standalone';
  try {
    // The address is installation-owned, never chosen by browser input.
    const response = await (deps.fetch ?? fetch)(
      'http://localhost:3791/api/harness/internal/classroom-evidence',
      {
        method: 'POST',
        headers: { authorization: `Bearer ${token}`, 'content-type': 'application/json' },
        body: JSON.stringify(report),
        cache: 'no-store',
        redirect: 'error',
        signal: AbortSignal.timeout(20000),
      },
    );
    if (response.ok) return 'recorded';
    return response.status === 422 ? 'rejected' : 'unavailable';
  } catch {
    return 'unavailable';
  }
}
