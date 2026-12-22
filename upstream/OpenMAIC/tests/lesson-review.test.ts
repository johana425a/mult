import { describe, expect, it, vi } from 'vitest';
import { applyFindings, parseFindings, readLesson, reviewLesson, REVIEW_ROUNDS } from '@/lib/server/lesson-review';
import { createSourceContract } from '@/lib/server/source-grounding';
import { isFailedReviewDraft, invalidateSourceFidelity } from '@/lib/source-material';
import type { Scene, Stage } from '@/lib/types/stage';

const box = (id: string, top: number, content: string, height = 80) => ({ id, type: 'text', left: 50, top, width: 900, height, rotate: 0,
  content, defaultFontName: '', defaultColor: '#333' });
const cell = (text: string, index: number) => ({ id: `c${index}`, colspan: 1, rowspan: 1, text });
const slide = (id: string, title: string, elements: unknown[], speeches: string[] = [], more: unknown[] = []) => ({
  id, stageId: 'stage', type: 'slide', title, order: 1,
  actions: [{ id: `${id}_spot`, type: 'spotlight', elementId: `${id}_a` }, ...speeches.map((text, index) => ({ id: `${id}_speech_${index}`, type: 'speech', text })), ...more],
  content: { type: 'slide', canvas: { id: `${id}_canvas`, viewportSize: 1000, viewportRatio: 0.5625, theme: {}, background: undefined,
    elements: [box(`${id}_title`, 50, `<p style="font-size:32px"><strong>${title}</strong></p>`), ...elements] } },
}) as unknown as Scene;
const quiz = () => ({ id: 'q', stageId: 'stage', type: 'quiz', title: '小测', order: 3, actions: [{ id: 'q_s', type: 'speech', text: '做三道题。' }],
  content: { type: 'quiz', questions: [{ id: 'q1', type: 'single', question: '竞争性抑制时 Vmax 怎样变化？',
    options: [{ value: 'A', label: '不变' }, { value: 'B', label: '减小' }], answer: ['B'], analysis: '竞争性抑制时 Vmax 不变。' }] } }) as unknown as Scene;
const lesson = () => [
  slide('one', '抑制类型', [box('one_a', 150, '<p style="font-size:24px">竞争性抑制：<strong>表观 Km 减小</strong>，Vmax 不变。</p><p style="font-size:24px">非竞争性抑制：Km 不变。</p>', 120)],
    ['先看竞争性抑制。它使 Vmax 减小。再看另一种。']),
  slide('two', '计算 Ki', [
    { id: 'two_f', type: 'latex', left: 50, top: 150, width: 900, height: 80, rotate: 0, latex: 'K_i = \\frac{2}{30/15-1} = 3', html: '<span class="katex"><span class="katex-html">x</span></span>' },
    { id: 'two_t', type: 'table', left: 50, top: 260, width: 900, height: 120, rotate: 0, outline: {}, colWidths: [0.5, 0.5], cellMinHeight: 40,
      data: [['[S]', 'v'].map(cell), ['5', '26'].map(cell), ['10', '40'].map(cell)] }], ['代入数据。']),
  quiz(),
];
const text = (scenes: Scene[]) => readLesson(scenes).flatMap(page => page.lines.map(line => `${line.id} [${line.label}] ${line.text}`));
const contract = createSourceContract('竞争性抑制：表观 Km 增大，Vmax 不变。\n[S] 5，10\nv 25，40', [], 100_000, '学会判断抑制类型')!;
const answer = (value: Record<string, unknown>) => JSON.stringify({ problems: [], missing: [], gaps: [], ...value });

describe('reading a finished lesson', () => {
  it('numbers everything the learner sees and hears', () => {
    expect(text(lesson())).toEqual([
      'p1.1 [slide] 抑制类型', 'p1.2 [slide] 竞争性抑制：表观 Km 减小，Vmax 不变。', 'p1.3 [slide] 非竞争性抑制：Km 不变。',
      'p1.4 [spoken] 先看竞争性抑制。', 'p1.5 [spoken] 它使 Vmax 减小。', 'p1.6 [spoken] 再看另一种。',
      'p2.1 [slide] 计算 Ki', 'p2.2 [formula] K_i = \\frac{2}{30/15-1} = 3', 'p2.3 [table row] [S] | v', 'p2.4 [table row] 5 | 26', 'p2.5 [table row] 10 | 40', 'p2.6 [spoken] 代入数据。',
      'p3.1 [question 1] 竞争性抑制时 Vmax 怎样变化？', 'p3.2 [option A] 不变', 'p3.3 [option B] 减小', 'p3.4 [answer key] B',
      'p3.5 [analysis, shown after submission] 竞争性抑制时 Vmax 不变。', 'p3.6 [spoken] 做三道题。']);
  });

  it('does not take the point of a decimal number for the end of a sentence', () => {
    expect(text([slide('one', 'pH', [], ['pH is 4.7 here. Then it rises.'])]).slice(1)).toEqual(['p1.2 [spoken] pH is 4.7 here.', 'p1.3 [spoken] Then it rises.']);
  });
});

describe('correcting a lesson where the fault stands', () => {
  const corrected = (value: Record<string, unknown>, scenes = lesson()) => {
    const findings = parseFindings(answer(value), readLesson(scenes))!;
    return applyFindings(scenes, findings);
  };

  it('changes one sentence, formula, table row or answer and leaves the rest alone', () => {
    const before = lesson();
    const { scenes, remake } = corrected({ problems: [
      { id: 'p1.2', kind: 'contradiction', why: '资料写的是增大。', fix: '竞争性抑制：表观 Km 增大，Vmax 不变。' },
      { id: 'p1.5', kind: 'contradiction', why: 'Vmax 不变。', fix: '它使表观 Km 增大。' },
      { id: 'p2.2', kind: 'number', why: '算错了。', fix: 'K_i = \\frac{2}{30/15-1} = 2' },
      { id: 'p2.4', kind: 'number', why: '资料是 25。', fix: '5 | 25' },
      { id: 'p3.4', kind: 'question', why: '答案应为 A。', fix: 'A' },
    ] }, before);
    expect(remake).toEqual([]);
    const lines = text(scenes);
    expect(lines).toContain('p1.2 [slide] 竞争性抑制：表观 Km 增大，Vmax 不变。');
    expect(lines).toContain('p1.3 [slide] 非竞争性抑制：Km 不变。');
    expect(lines.slice(3, 6)).toEqual(['p1.4 [spoken] 先看竞争性抑制。', 'p1.5 [spoken] 它使表观 Km 增大。', 'p1.6 [spoken] 再看另一种。']);
    expect(lines).toContain('p2.4 [table row] 5 | 25');
    expect(lines).toContain('p3.4 [answer key] A');
    const elements = (scenes[0].content as { canvas: { elements: Array<{ id: string; content?: string }> } }).canvas.elements;
    expect(elements.find(element => element.id === 'one_a')!.content).toContain('<strong>表观 Km 增大</strong>');
    const formula = (scenes[1].content as { canvas: { elements: Array<{ latex?: string; html?: string }> } }).canvas.elements.find(element => element.latex)!;
    expect(formula.latex).toMatch(/= 2$/);
    expect(formula.html).toContain('katex');
    // The lesson that was read is not touched.
    expect(text(before)).toEqual(text(lesson()));
  });

  it('leaves out the label and the id that a reader copies in front of its line', () => {
    const { scenes } = corrected({ problems: [
      { id: 'p1.2', kind: 'contradiction', why: '资料写的是增大。', fix: '[slide] 竞争性抑制：表观 Km 增大，Vmax 不变。' },
      { id: 'p1.5', kind: 'contradiction', why: 'Vmax 不变。', fix: 'p1.5 [spoken] 它使表观 Km 增大。' },
      { id: 'p3.5', kind: 'question', why: '说得不全。', fix: '[analysis, shown after submission] 竞争性抑制时 Vmax 不变，表观 Km 增大。' }],
      missing: [{ page: 2, why: '没有讲单位。', say: '[spoken] 结果的单位和 [S] 相同。' }] });
    const lines = text(scenes);
    expect(lines).toContain('p1.2 [slide] 竞争性抑制：表观 Km 增大，Vmax 不变。');
    expect(lines).toContain('p1.5 [spoken] 它使表观 Km 增大。');
    expect(lines).toContain('p3.5 [analysis, shown after submission] 竞争性抑制时 Vmax 不变，表观 Km 增大。');
    // Brackets that belong to the subject stay.
    expect(lines).toContain('p2.7 [spoken] 结果的单位和 [S] 相同。');
  });

  it('removes a line, and a spotlight on what is no longer there', () => {
    const scenes = [slide('one', '抑制类型', [box('one_a', 150, '<p style="font-size:24px">OCR 已核对。</p>'), box('one_b', 260, '<p style="font-size:24px">Km 不变。</p>')], ['本页经过识别。看 Km。'])];
    const { scenes: after } = corrected({ problems: [{ id: 'p1.2', kind: 'remark', why: '与内容无关。', fix: '' }, { id: 'p1.4', kind: 'remark', why: '与内容无关。', fix: '' }] }, scenes);
    expect(text(after)).toEqual(['p1.1 [slide] 抑制类型', 'p1.2 [slide] Km 不变。', 'p1.3 [spoken] 看 Km。']);
    expect(after[0].actions!.map(action => action.type)).toEqual(['speech']);
  });

  it('asks for the page again when a line cannot be corrected by itself', () => {
    const long = `${'很长的说明。'.repeat(60)}`;
    const { scenes, remake } = corrected({ problems: [
      { id: 'p2.2', kind: 'number', why: '公式不成立。', fix: 'K_i = \\frac{2' },
      { id: 'p2.4', kind: 'number', why: '列数不对。', fix: '5 | 25 | 1' },
      { id: 'p3.4', kind: 'question', why: '没有这个选项。', fix: 'D' },
      { id: 'p1.2', kind: 'subject', why: '太长。', fix: long },
      { id: 'p1.1', kind: 'subject', why: '要重做。', fix: null },
    ] });
    expect(remake.map(problem => problem.line.id).sort()).toEqual(['p1.1', 'p1.2', 'p2.2', 'p2.4', 'p3.4']);
    expect(text(scenes)).toEqual(text(lesson()));
  });

  it('adds a missing sentence to the narration, before a closing discussion', () => {
    const scenes = [slide('one', '抑制类型', [box('one_a', 150, '<p style="font-size:24px">Km 不变。</p>')], ['先看定义。'], [{ id: 'd', type: 'discussion', topic: '为什么？' }])];
    const { scenes: after } = corrected({ missing: [{ page: 1, why: '资料强调过。', say: '读斜率时至少取五个点 [src_3]。' }] }, scenes);
    expect(after[0].actions!.map(action => action.type)).toEqual(['spotlight', 'speech', 'speech', 'discussion']);
    expect(text(after)).toContain('p1.4 [spoken] 读斜率时至少取五个点。');
  });

  it('ignores an answer that names no line, changes nothing, or is no answer at all', () => {
    const pages = readLesson(lesson());
    expect(parseFindings('我觉得很好', pages)).toBeNull();
    expect(parseFindings('[]', pages)).toBeNull();
    expect(parseFindings(answer({ problems: [{ id: 'p9.1', why: '没有这一页。', fix: 'x' }, { id: 'p1.3', why: '重复。', fix: '非竞争性抑制：Km 不变。' }] }), pages)!.problems).toEqual([]);
  });
});

describe('the second reading of a lesson', () => {
  const run = (answers: string[], more: Partial<Parameters<typeof reviewLesson>[0]> = {}) => {
    const asked: string[] = [];
    const ask = vi.fn(async (_system: string, user: string) => { asked.push(user); return answers.shift() ?? answer({}); });
    const remake = vi.fn(async (scene: Scene, _faults: string[]) => [{ ...scene, id: `${scene.id}_again` } as Scene]);
    const addPage = vi.fn(async (gap: { title: string }) => [slide('added', gap.title, [], ['补上这一步。'])]);
    return { asked, ask, remake, addPage, result: reviewLesson({ contract, scenes: lesson(), ask, remake, addPage, ...more }) };
  };

  it('gives the program\'s own arithmetic to the reader and stops when nothing is left', async () => {
    const { asked, result } = run([answer({ problems: [{ id: 'p2.2', kind: 'number', why: '2/(2-1) 等于 2。', fix: 'K_i = \\frac{2}{30/15-1} = 2' }] })]);
    const { scenes, review } = await result;
    expect(asked[0]).toMatch(/RECALCULATED BY THE PROGRAM[\s\S]*p2\.2: ".*" is wrong, the result is 2\n/);
    expect(asked[1]).not.toContain('RECALCULATED BY THE PROGRAM');
    expect(asked).toHaveLength(2);
    expect(review.rounds.map(round => round.problems.length)).toEqual([1, 0]);
    expect(review.openPoints).toEqual([]);
    expect(review.unchecked).toBeUndefined();
    expect(text(scenes)).toContain('p2.2 [formula] K_i = \\frac{2}{30/15-1} = 2');
  });

  it('makes a page again and adds a page for an untaught part of the goal', async () => {
    const fixed = lesson();
    (fixed[1].content as unknown as { canvas: { elements: Array<{ latex?: string }> } }).canvas.elements[1].latex = 'K_i = 2';
    const { result, remake, addPage } = run([answer({ problems: [{ id: 'p1.1', kind: 'picture', why: '图上没有这条线。', fix: null }],
      gaps: [{ after_page: 1, why: '目标要求会算表观 Km。', title: '算表观 Km', teach: '用 14、25、40 算。' }] })], { scenes: fixed });
    const { scenes, review } = await result;
    expect(remake).toHaveBeenCalledTimes(1);
    expect(addPage.mock.calls[0][0]).toMatchObject({ title: '算表观 Km', afterPage: 1 });
    expect(scenes.map(scene => scene.id)).toEqual(['one_again', 'added', 'two', 'q']);
    expect(scenes.map(scene => scene.order)).toEqual([1, 2, 3, 4]);
    expect(review.openPoints).toEqual([]);
  });

  it('asks another question instead of cutting the example that a question repeats', async () => {
    const leak = answer({ problems: [
      { id: 'p1.2', kind: 'leak', why: '本页已给出第 1 题的结果。', fix: '' }, { id: 'p1.5', kind: 'leak', why: '讲解已说出结果。', fix: '看图。' }] });
    const before = lesson(), taught = text(before).filter(line => line.startsWith('p1.'));
    const { result, remake } = run([leak, leak, leak]);
    const { scenes, review } = await result;
    expect(text(scenes).filter(line => line.startsWith('p1.'))).toEqual(taught);
    expect(remake).toHaveBeenCalledTimes(REVIEW_ROUNDS - 1);
    const [scene, faults] = remake.mock.calls[0];
    expect(scene.type).toBe('quiz');
    expect(faults).toHaveLength(2);
    expect(faults[0]).toMatch(/^The lesson already works out "竞争性抑制：表观 Km 减小，Vmax 不变。"\. The question that asks for it needs another case/);
    // The learner is not warned of a repeated example.
    expect(review.openPoints.map(point => point.note).join()).not.toContain('结果');
  });

  it('tells the learner what is still open after the last reading, and makes no page nobody reads', async () => {
    const again = answer({ problems: [{ id: 'p1.1', kind: 'subject', why: '这里的说法资料没有。', fix: null }] });
    const { result, ask, remake } = run([again, again, again, again]);
    const { scenes, review } = await result;
    expect(ask).toHaveBeenCalledTimes(REVIEW_ROUNDS);
    expect(remake).toHaveBeenCalledTimes(REVIEW_ROUNDS - 1);
    expect(review.openPoints.map(point => point.page)).toEqual([1, 2]);
    expect(review.openPoints[0].note).toBe('这里的说法资料没有。');
    expect(review.openPoints[1].note).toContain('算得不对，应为 2。');
    expect(scenes).toHaveLength(3);
  });

  it('keeps the lesson and says so when it could not be read', async () => {
    const { result, ask } = run(['?', '?']);
    const { scenes, review } = await result;
    expect(ask).toHaveBeenCalledTimes(2);
    expect(scenes).toHaveLength(3);
    expect(review.unchecked).toBeTruthy();
    expect(review.openPoints.some(point => point.note.includes('还没有核对完'))).toBe(true);
  });

  it('stops at once when the learner cancels', async () => {
    const controller = new AbortController();
    const { result } = run([], { signal: controller.signal, ask: async () => { controller.abort(); return answer({}); } });
    await expect(result).rejects.toThrow();
  });
});

describe('lessons that were checked before', () => {
  const old = (status: 'verified' | 'needs_review', passed: boolean) => ({ id: 's', sourceFidelity: { version: 1, status, sourceSha256: 'x', guarantee: false,
    attempts: [{ attempt: 1, audit: { passed }, draftArtifact: 'a.json' }] } }) as unknown as Stage;

  it('only a draft whose check failed is kept out of the video export, not a lesson that was edited', () => {
    expect(isFailedReviewDraft(old('needs_review', false))).toBe(true);
    expect(isFailedReviewDraft(old('needs_review', true))).toBe(false);
    expect(isFailedReviewDraft(invalidateSourceFidelity(old('verified', true)))).toBe(false);
    expect(invalidateSourceFidelity(old('needs_review', false)).sourceFidelity!.status).toBe('needs_review');
  });
});
