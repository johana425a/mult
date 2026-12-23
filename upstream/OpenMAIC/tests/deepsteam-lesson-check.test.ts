// DeepSteam ADR 0021: a classroom closes with a 3-5 question quiz unless the
// learner wants it otherwise, and graded classroom answers reach the learner's
// record exactly once.
import { describe, expect, it, vi } from 'vitest';
import type { SceneOutline } from '@openmaic/generation';
import {
  ensureLessonCheck,
  isLessonCheck,
  LESSON_CHECK_GUIDANCE,
} from '../lib/deepsteam/lesson-check';
import {
  buildEvidence,
  EvidenceRejected,
  forwardEvidence,
  parseSubmission,
} from '../lib/server/deepsteam-quiz-evidence';
import { flushQuizEvidence, reportQuizEvidence } from '../lib/deepsteam/quiz-evidence';
import type { PersistedClassroomData } from '../lib/server/classroom-storage';

const slide = (id: string, keyPoints: string[]): SceneOutline => ({
  id,
  type: 'slide',
  title: id,
  description: '',
  keyPoints,
  order: 0,
});

describe('closing quiz in every classroom', () => {
  it('appends a lesson check covering the key points when the model planned none', () => {
    const outlines = ensureLessonCheck(
      [
        slide('a', ['Chemiosmosis', 'Proton gradient']),
        slide('b', ['Proton gradient', 'ATP synthase']),
      ],
      'Write everything in Simplified Chinese (中文).',
      () => 'check-id',
    );
    expect(outlines).toHaveLength(3);
    const check = outlines[2];
    expect(check).toMatchObject({ id: 'check-id', type: 'quiz', title: '课后小测', order: 3 });
    expect(check.keyPoints).toEqual(['Chemiosmosis', 'Proton gradient', 'ATP synthase']);
    expect(check.quizConfig?.questionCount).toBe(4);
    expect(check.quizConfig?.questionTypes).toContain('text');
    expect(check.description).toContain('scoring points');
    expect(isLessonCheck(outlines, 2)).toBe(true);
    expect(isLessonCheck(outlines, 1)).toBe(false);
  });

  it('keeps a final quiz the model planned but holds it to 3-5 questions with a short answer', () => {
    const planned: SceneOutline = {
      ...slide('q', ['x']),
      type: 'quiz',
      title: 'Review',
      quizConfig: { questionCount: 12, difficulty: 'hard', questionTypes: ['single'] },
    };
    const [, last] = ensureLessonCheck([slide('a', []), planned], 'English', () => 'unused');
    expect(last.id).toBe('q');
    expect(last.quizConfig).toEqual({
      questionCount: 5,
      difficulty: 'hard',
      questionTypes: ['single', 'text'],
    });
    const [, small] = ensureLessonCheck(
      [
        slide('a', []),
        {
          ...planned,
          quizConfig: { questionCount: 1, difficulty: 'easy', questionTypes: ['text'] },
        },
      ],
      'English',
      () => 'unused',
    );
    expect(small.quizConfig?.questionCount).toBe(3);
    // Applying it twice changes nothing.
    const twice = ensureLessonCheck(
      ensureLessonCheck([slide('a', [])], 'English', () => 'c1'),
      'English',
      () => 'c2',
    );
    expect(twice).toHaveLength(2);
    expect(twice[1].description.split(LESSON_CHECK_GUIDANCE)).toHaveLength(2);
    expect(twice[1].title).toBe('Lesson check');
  });

  it('puts no quiz into a lesson whose learner refused one', () => {
    const planned: SceneOutline = { ...slide('q', ['x']), type: 'quiz', order: 2 };
    for (const outlines of [
      [slide('a', []), slide('b', [])],
      [slide('a', []), planned, slide('b', []), { ...planned, id: 'end' }],
    ]) {
      const pages = ensureLessonCheck(outlines, 'English', () => 'x', 'refused');
      expect(pages.map(({ id, order }) => [id, order])).toEqual([
        ['a', 1],
        ['b', 2],
      ]);
    }
    // There is no lesson without a page.
    expect(ensureLessonCheck([planned], 'English', () => 'x', 'refused')).toHaveLength(1);
  });

  it('keeps the number and the kinds of questions that the learner asked for', () => {
    const quiz = (questionCount: number, questionTypes: ('single' | 'multiple' | 'text')[]) =>
      ensureLessonCheck(
        [
          slide('a', []),
          {
            ...slide('q', ['x']),
            type: 'quiz',
            quizConfig: { questionCount, difficulty: 'easy', questionTypes },
          },
        ],
        'English',
        () => 'x',
        'asked',
      )[1];
    expect(quiz(10, ['single']).quizConfig).toEqual({
      questionCount: 10,
      difficulty: 'easy',
      questionTypes: ['single'],
    });
    expect(quiz(1, ['text']).quizConfig?.questionCount).toBe(1);
    expect(quiz(300, ['single']).quizConfig?.questionCount).toBe(20);
    expect(quiz(10, ['single']).description).toContain('write exactly these and no others');
    expect(quiz(10, ['single']).description).not.toContain('Include at least one');
    // Asked for, and forgotten in the plan: the usual quiz is better than none.
    const [, added] = ensureLessonCheck([slide('a', ['x'])], 'English', () => 'x', 'asked');
    expect(added.quizConfig?.questionCount).toBe(4);
  });

  it('leaves an empty outline alone', () => {
    expect(ensureLessonCheck([], 'English', () => 'x')).toEqual([]);
    expect(ensureLessonCheck([], 'English', () => 'x', 'refused')).toEqual([]);
  });
});

function classroom(): PersistedClassroomData {
  return {
    id: 'room_1',
    createdAt: '2026-12-22T00:00:00Z',
    stage: { id: 'room_1', name: 'Oxidative phosphorylation' } as PersistedClassroomData['stage'],
    scenes: [
      { id: 'mid', type: 'quiz', title: 'Warm-up', content: { type: 'quiz', questions: [] } },
      {
        id: 'final',
        type: 'quiz',
        title: 'Lesson check',
        content: {
          type: 'quiz',
          questions: [
            {
              id: 'q1',
              type: 'single',
              question: 'Where is ATP synthase?',
              options: [
                { label: 'Matrix', value: 'A' },
                { label: 'Inner membrane', value: 'B' },
              ],
              answer: ['B'],
              analysis: 'Inner membrane.',
              points: 10,
            },
            {
              id: 'q2',
              type: 'short_answer',
              question: 'Why does it rotate?',
              commentPrompt: '(1) proton flow 50% (2) rotary catalysis 50%',
              analysis: 'Proton flow turns the c-ring.',
              points: 10,
            },
            {
              id: 'q3',
              type: 'single',
              question: 'Skipped',
              options: [],
              answer: ['A'],
              points: 5,
            },
          ],
        },
      },
    ] as unknown as PersistedClassroomData['scenes'],
  };
}

describe('classroom answers as evidence', () => {
  it('takes the question and key from the saved classroom and regrades choices', () => {
    const report = buildEvidence(
      classroom(),
      parseSubmission({
        classroomId: 'room_1',
        sceneId: 'final',
        attemptId: 'attempt-1',
        answers: { q1: 'A', q2: 'Protons flow through it.' },
        // A forged full score on the choice question is ignored.
        results: [
          { questionId: 'q1', earned: 10 },
          { questionId: 'q2', earned: 6, aiComment: 'Misses rotary catalysis.' },
        ],
        answeredAt: 1000,
      }),
    );
    expect(report.lesson_title).toBe('Oxidative phosphorylation');
    expect(
      report.answers.map((answer) => [answer.question_id, answer.earned, answer.final_check]),
    ).toEqual([
      ['q1', 0, true],
      ['q2', 6, true],
    ]);
    expect(report.answers[0]).toMatchObject({
      correct_answer: 'B',
      options: { A: 'Matrix', B: 'Inner membrane' },
    });
    expect(report.answers[1]).toMatchObject({
      comment: 'Misses rotary catalysis.',
      answered_at: 1000,
    });
  });

  it('skips ungraded short answers and clamps scores to the question points', () => {
    const base = { classroomId: 'room_1', sceneId: 'final', attemptId: 'a', answers: { q2: 'x' } };
    expect(buildEvidence(classroom(), parseSubmission({ ...base, results: [] })).answers).toEqual(
      [],
    );
    const [answer] = buildEvidence(
      classroom(),
      parseSubmission({ ...base, results: [{ questionId: 'q2', earned: 99 }] }),
    ).answers;
    expect(answer.earned).toBe(10);
  });

  it('rejects reports for scenes that are not quizzes of this classroom', () => {
    expect(() =>
      buildEvidence(
        classroom(),
        parseSubmission({
          classroomId: 'room_1',
          sceneId: 'nope',
          attemptId: 'a',
          answers: {},
          results: [],
        }),
      ),
    ).toThrow(EvidenceRejected);
    expect(() =>
      parseSubmission({ classroomId: '../x', sceneId: 's', attemptId: 'a', answers: {} }),
    ).toThrow(EvidenceRejected);
    expect(() => parseSubmission(null)).toThrow(EvidenceRejected);
  });

  it('forwards with the service token and maps the portal answer', async () => {
    const report = { classroom_id: 'room_1', lesson_title: '', answers: [] };
    const send = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }));
    await expect(
      forwardEvidence(report, { fetch: send, token: async () => 'secret' }),
    ).resolves.toBe('recorded');
    expect(send.mock.calls[0][0]).toBe(
      'http://localhost:3791/api/harness/internal/classroom-evidence',
    );
    expect(send.mock.calls[0][1].headers.authorization).toBe('Bearer secret');
    await expect(forwardEvidence(report, { fetch: send, token: async () => null })).resolves.toBe(
      'standalone',
    );
    send.mockResolvedValueOnce(new Response('{}', { status: 422 }));
    await expect(forwardEvidence(report, { fetch: send, token: async () => 't' })).resolves.toBe(
      'rejected',
    );
    send.mockResolvedValueOnce(new Response('{}', { status: 503 }));
    await expect(forwardEvidence(report, { fetch: send, token: async () => 't' })).resolves.toBe(
      'unavailable',
    );
    send.mockRejectedValueOnce(new Error('ECONNREFUSED'));
    await expect(forwardEvidence(report, { fetch: send, token: async () => 't' })).resolves.toBe(
      'unavailable',
    );
  });
});

function memoryStorage() {
  const values = new Map<string, string>();
  return {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => void values.set(key, value),
  };
}

describe('browser outbox', () => {
  const input = {
    classroomId: 'room_1',
    sceneId: 'final',
    attemptId: 'attempt-1',
    answers: { q1: 'B' },
    results: [{ questionId: 'q1', correct: true, status: 'correct' as const, earned: 10 }],
  };

  it('keeps a graded quiz while the service is down and sends it once it is back', async () => {
    const storage = memoryStorage();
    const down = vi.fn().mockRejectedValue(new Error('offline'));
    await expect(reportQuizEvidence(input, { storage, fetch: down, now: () => 5 })).resolves.toBe(
      1,
    );
    // Grading the same attempt again replaces, not duplicates, the kept report.
    await expect(reportQuizEvidence(input, { storage, fetch: down, now: () => 6 })).resolves.toBe(
      1,
    );
    const up = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }));
    await expect(flushQuizEvidence({ storage, fetch: up })).resolves.toBe(0);
    expect(up).toHaveBeenCalledTimes(1);
    expect(JSON.parse(up.mock.calls[0][1].body)).toMatchObject({
      classroomId: 'room_1',
      answeredAt: 6,
    });
  });

  it('drops reports the service can never accept and keeps those it asks to resend', async () => {
    const storage = memoryStorage();
    await reportQuizEvidence(input, {
      storage,
      fetch: vi.fn().mockResolvedValue(new Response('{}', { status: 422 })),
    });
    await expect(flushQuizEvidence({ storage, fetch: vi.fn() })).resolves.toBe(0);
    await reportQuizEvidence(input, {
      storage,
      fetch: vi.fn().mockResolvedValue(new Response('{}', { status: 503 })),
    });
    await expect(
      flushQuizEvidence({
        storage,
        fetch: vi.fn().mockResolvedValue(new Response('{}', { status: 503 })),
      }),
    ).resolves.toBe(1);
  });
});
