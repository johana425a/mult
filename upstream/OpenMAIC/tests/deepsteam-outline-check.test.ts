// DeepSteam: a reply that is not a usable outline must fail at the outline
// step, not on every page after all retries.
import { describe, expect, it, vi } from 'vitest';
import { generateSceneOutlinesFromRequirements } from '../packages/@openmaic/generation/src/outline-generator';

const outlinesFrom = (reply: unknown, warn = vi.fn()) =>
  generateSceneOutlinesFromRequirements(
    { requirement: 'Cell respiration' },
    undefined,
    undefined,
    async () => JSON.stringify(reply),
    { logger: { debug: vi.fn(), info: vi.fn(), warn, error: vi.fn() } },
  );

describe('scene outlines from the model', () => {
  it.each([
    ['numbers instead of pages', [1, 2, 3]],
    ['pages without a title', { outlines: [{ type: 'slide' }, { type: 'quiz', title: '  ' }] }],
    ['no page at all', { outlines: [] }],
  ])('rejects %s', async (_name, reply) => {
    expect(await outlinesFrom(reply)).toEqual({
      success: false,
      error: 'Failed to parse scene outlines response',
    });
  });

  it('keeps the usable pages in order and reads an unknown page type as a slide', async () => {
    const warn = vi.fn();
    const result = await outlinesFrom(
      {
        languageDirective: 'Teach in Chinese.',
        outlines: [
          { title: '糖酵解', type: 'lecture', description: '', keyPoints: [] },
          { type: 'slide' },
          { title: '小测', type: 'quiz', description: '', keyPoints: [] },
        ],
      },
      warn,
    );
    expect(result.data?.outlines.map(({ title, type, order }) => [title, type, order])).toEqual([
      ['糖酵解', 'slide', 1],
      ['小测', 'quiz', 2],
    ]);
    expect(warn).toHaveBeenCalledWith('Dropped 1 scene outline(s) without a title');
  });

  it.each([
    ['refused', 'refused'],
    ['asked', 'asked'],
    ['open', undefined],
    [{ questions: 4 }, undefined],
    [undefined, undefined],
  ])('reads what the learner wants of the closing quiz: %s', async (closingQuiz, wish) => {
    const outlines = [{ title: '糖酵解', type: 'slide', description: '', keyPoints: [] }];
    expect((await outlinesFrom({ closingQuiz, outlines })).data?.closingQuiz).toBe(wish);
  });
});
