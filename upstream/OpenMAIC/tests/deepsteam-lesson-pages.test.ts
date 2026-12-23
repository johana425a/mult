// DeepSteam (ADR 0059): how many pages a lesson gets. The whole lesson writer runs here with a scripted model, so these
// tests show what each step is asked and what becomes of its answers, not how good a real model's pages are.
import { promises as fs, mkdtempSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

type Step = 'outline' | 'page' | 'quiz' | 'narration' | 'review';
interface Call { step: Step; user: string }
const model = vi.hoisted(() => ({ calls: [] as Array<{ step: string; user: string }>, answer: (_step: string, _user: string): unknown => null }));

vi.mock('@/lib/ai/llm', async original => ({
  ...(await original<typeof import('@/lib/ai/llm')>()),
  callLLM: async ({ messages: [system, user] }: { messages: Array<{ content: string }> }) => {
    const step = /^# Scene Outline Generator/.test(system.content) ? 'outline' : /^# Slide Content/.test(system.content) ? 'page'
      : /^# Quiz Content/.test(system.content) ? 'quiz' : /^# (?:Slide|Quiz) Action/.test(system.content) ? 'narration' : 'review';
    model.calls.push({ step, user: user.content });
    return { text: JSON.stringify(model.answer(step, user.content)), finishReason: 'stop' };
  },
}));
vi.mock('@/lib/server/resolve-model', async original => ({
  ...(await original<typeof import('@/lib/server/resolve-model')>()),
  resolveModel: async () => ({ model: {}, modelInfo: { contextWindow: 400_000, outputWindow: 32_000 }, modelString: 'test/scripted', modelId: 'scripted',
    providerId: 'openai', apiKey: 'made-up', baseUrl: '' }),
}));

const root = mkdtempSync(path.join(os.tmpdir(), 'lesson-pages-'));
const settings = { OPENMAIC_DATA_DIR: path.join(root, 'data'), OPENMAIC_CLASSROOMS_DIR: path.join(root, 'classrooms') };
const before = Object.keys(settings).map(name => [name, process.env[name]] as const);
let generateClassroom: typeof import('../lib/server/classroom-generation').generateClassroom;
beforeAll(async () => {
  Object.assign(process.env, settings);
  ({ generateClassroom } = await import('../lib/server/classroom-generation'));
}, 60_000);
afterAll(async () => {
  for (const [name, value] of before) if (value === undefined) delete process.env[name]; else process.env[name] = value;
  await fs.rm(root, { recursive: true, force: true });
});
beforeEach(() => { model.calls.length = 0; });

const box = (id: string, top: number, size: number, lines: string[]) => ({ id, type: 'text', left: 60, top, width: 880, height: 30 + 36 * lines.length,
  content: lines.map(line => `<p style="font-size:${size}px">${line}</p>`).join(''), defaultFontName: '', defaultColor: '#333333' });
/** A page with `boxes` text boxes of four full lines each; two of them are the most that one page holds. */
const slide = (title: string, boxes: number, words = title) => ({ background: { type: 'solid', color: '#ffffff' }, elements: [box('title', 50, 32, [title]),
  ...Array.from({ length: boxes }, (_, index) => box(`body${index + 1}`, 130 + index * 180, 24,
    Array.from({ length: 4 }, (_, line) => `${words}，第 ${index + 1} 段第 ${line + 1} 行：先从图上读出这一点的氧分压，再代入关系式核对一次。`)))] });
const quiz = [1, 2, 3].map(number => ({ id: `q${number}`, type: 'single', question: `第 ${number} 题`, options: [{ label: '对', value: 'A' }, { label: '不对', value: 'B' }], answer: ['A'], analysis: '见讲义。' }));
const outline = (id: string, title: string, more: object = {}) => ({ id, type: 'slide', title, description: title, keyPoints: [`${title}的要点`], order: 1, ...more });
const nothing = { problems: [], missing: [], gaps: [] };
const asked = (step: Step): string[] => (model.calls as Call[]).filter(call => call.step === step).map(call => call.user);

const lesson = (requirement: string) => generateClassroom({ requirement, pdfContent: { text: '血红蛋白有四个亚基。氧解离曲线呈 S 形。', images: [] } }, { baseUrl: '' });
const slides = (scenes: Awaited<ReturnType<typeof lesson>>['scenes']) => scenes.filter(scene => scene.type === 'slide').map(scene => scene.title);

describe('the number of pages', { timeout: 30_000 }, () => {
  it('stays what the learner asked for: a page that is too full twice is written a third time, shorter', async () => {
    const versions = [4, 3, 2];
    model.answer = (step, user) => step === 'outline' ? { languageDirective: '中文', courseTitle: '血红蛋白', outlines: [outline('s1', '亚基', { onePage: true }), outline('s2', '曲线', { onePage: true })] }
      : step === 'page' ? slide(/Title: 亚基|亚基的要点/.test(user) ? '亚基' : '曲线', /亚基的要点/.test(user) ? versions.shift() ?? 1 : 1)
      : step === 'quiz' ? quiz : step === 'narration' ? [{ type: 'text', content: '看这一页。' }]
      : { ...nothing, gaps: [{ after_page: 1, why: '没讲血红素', title: '血红素', teach: '四个血红素' }] };
    const { scenes } = await lesson('用两页讲清血红蛋白');
    expect(asked('outline')).toHaveLength(1);
    expect(asked('outline')[0]).toContain('NUMBER OF PAGES');
    expect(slides(scenes)).toEqual(['亚基', '曲线']);
    const first = asked('page').filter(user => user.includes('亚基的要点'));
    expect(first).toHaveLength(3);
    expect(first[0]).not.toContain('holds more than one page can show');
    expect(first[1]).toContain('holds more than one page can show');
    expect(first[1]).not.toContain('The learner asked for a fixed number of pages');
    expect(first[2]).toContain('The learner asked for a fixed number of pages');
    // The second reader is told so as well, and a page it wants all the same is not added.
    expect(asked('review')[0]).toContain('gaps: leave this list empty');
  });

  it('may be more than the topics when the learner did not ask for a number', async () => {
    model.answer = (step, user) => step === 'outline' ? { languageDirective: '中文', courseTitle: '血红蛋白', outlines: [outline('s1', '亚基')] }
      : step === 'page' ? slide('亚基', 3) : step === 'quiz' ? quiz : step === 'narration' ? [{ type: 'text', content: `看这一页。${user.length}` }] : nothing;
    const { scenes } = await lesson('讲清血红蛋白');
    expect(asked('page')).toHaveLength(2);
    expect(slides(scenes)).toEqual(['亚基', '亚基（续 2）']);
    expect(asked('review')[0]).toContain('gaps: a part of the goal that no page teaches');
  });

  it('does not grow when one page of a topic is made again', async () => {
    let round = 0;
    model.answer = (step, user) => step === 'outline' ? { languageDirective: '中文', courseTitle: '血红蛋白', outlines: [outline('s1', '亚基')] }
      : step === 'page' ? slide('亚基', user.includes('Correct these faults') ? 1 : 3, user.includes('Correct these faults') ? '改过的一段' : '亚基')
      : step === 'quiz' ? quiz : step === 'narration' ? [{ type: 'text', content: '看这一页。' }]
      : ++round > 1 ? nothing : { ...nothing, problems: [{ id: 'p2.2', kind: 'subject', why: '第三段说错了', fix: null }] };
    const { scenes } = await lesson('讲清血红蛋白');
    const again = asked('page').filter(user => user.includes('Correct these faults'));
    expect(again).toHaveLength(1);
    // The writer gets the title without its mark, and learns what stands on the other page of the topic.
    expect(again[0]).not.toContain('亚基（续');
    expect(again[0]).toContain('This page is number 2 of the 2 pages of its topic');
    expect(again[0]).toContain('亚基，第 1 段第 1 行');
    expect(slides(scenes)).toEqual(['亚基', '亚基（续 2）']);
    expect(JSON.stringify(scenes[1].content)).toContain('改过的一段');
  });
});

describe('the closing quiz', { timeout: 30_000 }, () => {
  const written = (step: string, more: object, questions: unknown[] = quiz) => step === 'outline'
    ? { languageDirective: '中文', courseTitle: '血红蛋白', outlines: [outline('s1', '亚基')], ...more }
    : step === 'page' ? slide('亚基', 1) : step === 'quiz' ? questions : step === 'narration' ? [{ type: 'text', content: '看这一页。' }] : nothing;
  const types = (scenes: Awaited<ReturnType<typeof lesson>>['scenes']) => scenes.map(scene => scene.type);

  it('is not put into a lesson whose learner wants none', async () => {
    model.answer = step => written(step, { closingQuiz: 'refused' });
    const { scenes } = await lesson('用一页讲清血红蛋白的亚基，不要小测');
    expect(asked('outline')[0]).toContain('`closingQuiz`');
    expect(types(scenes)).toEqual(['slide']);
    expect(asked('quiz')).toHaveLength(0);
  });

  it('has the number of questions the learner asked for', async () => {
    model.answer = step => written(step, { closingQuiz: 'asked', outlines: [outline('s1', '亚基'),
      outline('q', '小测', { type: 'quiz', quizConfig: { questionCount: 7, difficulty: 'easy', questionTypes: ['single'] } })] });
    const { scenes } = await lesson('讲清血红蛋白的亚基，最后出 7 道单选题');
    expect(types(scenes)).toEqual(['slide', 'quiz']);
    expect(asked('quiz')[0]).toMatch(/7/);
    expect(asked('quiz')[0]).toContain('write exactly these and no others');
  });

  it('never stands in a lesson without a question, and the other pages stay', async () => {
    model.answer = step => written(step, {}, []);
    const { scenes } = await lesson('讲清血红蛋白的亚基');
    expect(asked('quiz')).toHaveLength(3);
    expect(asked('quiz')[1]).toContain('The quiz holds no question.');
    expect(types(scenes)).toEqual(['slide']);
  });

  it('keeps its questions when the second reader strikes all of them out', async () => {
    model.answer = step => step === 'review' && asked('review').length === 1
      ? { ...nothing, problems: [{ id: 'p2.1', kind: 'question', why: '不要这道题', fix: '' }] }
      : written(step, {}, asked('quiz').length === 1 ? quiz : []);
    const { scenes } = await lesson('讲清血红蛋白的亚基');
    expect(asked('quiz').length).toBeGreaterThan(1);
    expect(types(scenes)).toEqual(['slide', 'quiz']);
    expect((scenes[1].content as { questions: unknown[] }).questions).toHaveLength(3);
  });
});
