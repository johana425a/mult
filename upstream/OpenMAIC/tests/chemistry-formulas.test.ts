import { describe, expect, it } from 'vitest';
import katexPackage from 'katex';
import { generateSceneContent, postProcessInteractiveHtml, type SceneOutline } from '@openmaic/generation';
import katex from '@/lib/katex';
import { renderLatexToHtml, renderQuizMathText } from '@/lib/quiz/math-text';

const REACTION = '\\ce{H2O2 -> H2O + O2}';
/** The text of a drawn formula. The stroke of `≠` is a sign of its own there. */
const seen = (html: string) => html.replace(/<[^>]*>|[\u200b\u0338\ue020]/g, '').replace(/\u00a0/g, ' ');
const isRefused = (html: string) => /katex-error|#cc0000/.test(html);

async function drawnOnPage(latex: string): Promise<string | undefined> {
  const outline: SceneOutline = { id: 'one', type: 'slide', title: '过氧化氢酶', description: '催化的反应', keyPoints: ['反应式'], order: 0 };
  const page = { background: { type: 'solid', color: '#ffffff' }, elements: [{ id: 'formula', type: 'latex', left: 80, top: 200, width: 600, height: 60, latex, color: '#000000' }] };
  const content = await generateSceneContent(outline, async () => JSON.stringify(page));
  return (content as unknown as { elements: { type: string; html?: string }[] }).elements.find(element => element.type === 'latex')?.html;
}

describe('chemical formulas in a lesson', () => {
  it.each([REACTION, '\\ce{Ca^2+}', '\\pu{25 mmol/L}'])('draws %s in a question', (latex) => {
    expect(renderLatexToHtml(latex)).toContain('katex-html');
  });

  it('draws a reaction on a page instead of a red error', async () => {
    const html = await drawnOnPage(REACTION);
    expect(html).toContain('katex-html');
    expect(html).not.toContain('katex-error');
  });
});

describe('units and percent signs in a lesson', () => {
  // KaTeX alone refuses the first four and drops everything behind the percent sign of the last.
  const FORMULAS: [latex: string, seen: string][] = [
    ['30.5\\ \\text{kJ·mol}^{-1}', '30.5 kJ⋅mol−1'],
    ['\\text{a≠b}', 'a=b'],
    ['V_{\\text{最大·值}}', 'V最大⋅值'],
    ['\\text{∑}', '∑'],
    ['x = 10% + y', 'x=10%+y'],
  ];

  it.each(FORMULAS)('are drawn for %s', async (latex, text) => {
    const alone = katexPackage.renderToString(latex, { throwOnError: false, output: 'html' });
    expect(isRefused(alone) || seen(alone) !== text).toBe(true);
    expect(seen(katex.renderToString(latex, { throwOnError: true, output: 'html' }))).toBe(text);
    expect(seen((await drawnOnPage(latex))!)).toBe(text);
  });

  it('are drawn on an interactive page', () => {
    const html = postProcessInteractiveHtml('<html><head></head><body>\\(x\\)</body></html>');
    const written = html.match(/const katexOptions = (\{[\s\S]*?\n {4}\});/)![1];
    const { preProcess, ...options } = new Function(`return ${written}`)();
    for (const [latex, text] of FORMULAS) {
      const drawn = katexPackage.renderToString(preProcess(latex), { ...options, output: 'html' });
      expect(isRefused(drawn)).toBe(false);
      expect(seen(drawn)).toBe(text);
    }
    expect(preProcess('10\\% + 5%')).toBe('10\\% + 5\\%');
  });
});

describe('a formula between dollar signs in a question', () => {
  const read = (text: string) =>
    renderQuizMathText(text).map((part) => (part.type === 'math' ? `⟦${part.value}⟧` : part.value)).join('');

  it.each([
    ['形成 $ESI$ 和 $[ESI]$，$cAMP$ 增加，$NAD+$ 减少', '形成 ⟦ESI⟧ 和 ⟦[ESI]⟧，⟦cAMP⟧ 增加，⟦NAD+⟧ 减少'],
    ['酶的 $V_{\\text{最大}}$ 是 $30.5\\ \\text{kJ·mol}^{-1}$ 吗？', '酶的 ⟦V_{\\text{最大}}⟧ 是 ⟦30.5\\ \\text{kJ·mol}^{-1}⟧ 吗？'],
    ['速度为 $25、40、57$，范围 $0.25–1.65$，抑制 $10\\%$', '速度为 ⟦25、40、57⟧，范围 ⟦0.25–1.65⟧，抑制 ⟦10\\%⟧'],
  ])('may be a name, a unit or numbers: %s', (written, drawn) => {
    expect(read(written)).toBe(drawn);
  });

  it.each(['花了 $5 和 $10', '$5/$10', '$5、$10 两种', '$HOME/$PATH', 'costs $5 or $10', '$\\unknown{x}$'])('is not made of %s', (text) => {
    expect(read(text)).toBe(text);
  });
});
