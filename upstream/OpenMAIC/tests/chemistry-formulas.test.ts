import { describe, expect, it } from 'vitest';
import { generateSceneContent, type SceneOutline } from '@openmaic/generation';
import { renderLatexToHtml } from '@/lib/quiz/math-text';

const REACTION = '\\ce{H2O2 -> H2O + O2}';

describe('chemical formulas in a lesson', () => {
  it.each([REACTION, '\\ce{Ca^2+}', '\\pu{25 mmol/L}'])('draws %s in a question', (latex) => {
    expect(renderLatexToHtml(latex)).toContain('katex-html');
  });

  it('draws a reaction on a page instead of a red error', async () => {
    const outline: SceneOutline = { id: 'one', type: 'slide', title: '过氧化氢酶', description: '催化的反应', keyPoints: ['反应式'], order: 0 };
    const page = { background: { type: 'solid', color: '#ffffff' }, elements: [{ id: 'reaction', type: 'latex', left: 80, top: 200, width: 600, height: 60, latex: REACTION, color: '#000000' }] };
    const content = await generateSceneContent(outline, async () => JSON.stringify(page));
    const [reaction] = (content as unknown as { elements: { type: string; html?: string }[] }).elements.filter(element => element.type === 'latex');
    expect(reaction?.html).toContain('katex-html');
    expect(reaction?.html).not.toContain('katex-error');
  });
});
