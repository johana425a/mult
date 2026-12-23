import { describe, expect, it } from 'vitest';
import { buildStateContext } from '@/lib/orchestration/summarizers/state-context';
import { gradeChoiceQuestions, quizVerdict } from '@/lib/quiz/grading';
import type { StatelessChatRequest } from '@/lib/types/chat';
import type { QuizQuestion } from '@/lib/types/stage';

const question = (id: string, extra: Partial<QuizQuestion> = {}) =>
  ({
    id,
    type: 'short_answer',
    question: `说明 ${id}`,
    points: 20,
    ...extra,
  }) as QuizQuestion;

describe('what a graded question is called', () => {
  it('names an answer that lost points partly correct, though it passes', () => {
    // 16 of 20 is the 80 % from which a short answer counts for the learner.
    expect(quizVerdict({ status: 'correct', earned: 16 }, 20)).toBe('partial');
    expect(quizVerdict({ status: 'incorrect', earned: 4 }, 20)).toBe('partial');
  });

  it('keeps full marks correct and no marks incorrect', () => {
    expect(quizVerdict({ status: 'correct', earned: 20 }, 20)).toBe('correct');
    expect(quizVerdict({ status: 'incorrect', earned: 0 }, 20)).toBe('incorrect');
    expect(quizVerdict({ status: 'correct', earned: 1 })).toBe('correct');
  });

  it('never calls a choice question partly correct', () => {
    const choice = question('c', {
      type: 'single',
      points: 10,
      options: [
        { value: 'A', label: '不变' },
        { value: 'B', label: '减小' },
      ],
      answer: ['A'],
    });
    const verdicts = ['A', 'B'].map((given) => {
      const [result] = gradeChoiceQuestions([choice], { c: given });
      return quizVerdict(result, choice.points);
    });
    expect(verdicts).toEqual(['correct', 'incorrect']);
  });
});

it('tells the classroom teacher the same as the report', () => {
  const context = buildStateContext({
    stage: { id: 'stage', name: '酶' },
    scenes: [
      {
        id: 'quiz',
        stageId: 'stage',
        type: 'quiz',
        title: '小测',
        order: 0,
        content: { type: 'quiz', questions: [question('Km')] },
      },
    ],
    currentSceneId: 'quiz',
    mode: 'playback',
    quizResults: {
      sceneId: 'quiz',
      answers: { Km: '底物浓度' },
      results: [{ questionId: 'Km', correct: true, status: 'correct', earned: 16 }],
    },
  } as unknown as StatelessChatRequest['storeState']);
  expect(context).toContain('Verdict: PARTIAL (16/20 pts)');
});
