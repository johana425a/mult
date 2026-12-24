// DeepSteam (ADR 0059): a lesson takes many calls and many minutes. A service that is busy for a minute, a computer that
// slept and a file that a virus scanner holds do not end it, and a lesson that did stop goes on where it stopped.
import { promises as fs, mkdtempSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { APICallError } from 'ai';
import { LESSON_WAITS, withGenerationRetry } from '@openmaic/generation';

type Step = 'outline' | 'page' | 'quiz' | 'narration' | 'review';
interface Reply { text: string; finishReason: string }
const model = vi.hoisted(() => ({ calls: [] as Array<{ step: string; user: string }>, answer: (_step: string, _user: string): unknown => null }));

vi.mock('@/lib/ai/llm', async original => ({
  ...(await original<typeof import('@/lib/ai/llm')>()),
  callLLM: async ({ messages: [system, user] }: { messages: Array<{ content: string }> }) => {
    const step = /^# Scene Outline Generator/.test(system.content) ? 'outline' : /^# Slide Content/.test(system.content) ? 'page'
      : /^# Quiz Content/.test(system.content) ? 'quiz' : /^# (?:Slide|Quiz) Action/.test(system.content) ? 'narration' : 'review';
    model.calls.push({ step, user: user.content });
    const answer = model.answer(step, user.content);
    if (answer instanceof Error) throw answer;
    return (answer as Reply)?.finishReason ? answer : { text: JSON.stringify(answer), finishReason: 'stop' };
  },
}));
vi.mock('@/lib/server/resolve-model', async original => ({
  ...(await original<typeof import('@/lib/server/resolve-model')>()),
  // Each attempt reaches the model by a new name, as in DeepSteam.
  resolveModel: async () => ({ model: { provider: 'deepsteam', modelId: `dsexec_${Math.random()}` }, modelInfo: { contextWindow: 400_000, outputWindow: 32_000 },
    modelString: 'test/scripted', modelId: 'scripted', providerId: 'openai', apiKey: 'made-up', baseUrl: '' }),
}));

const root = mkdtempSync(path.join(os.tmpdir(), 'lesson-goes-on-'));
const jobs = path.join(root, 'data', 'classroom-jobs');
const settings = { OPENMAIC_DATA_DIR: path.join(root, 'data'), OPENMAIC_CLASSROOMS_DIR: path.join(root, 'classrooms') };
const before = Object.keys(settings).map(name => [name, process.env[name]] as const);
let run: typeof import('../lib/server/classroom-job-runner').runClassroomGenerationJob;
let store: typeof import('../lib/server/classroom-job-store');
let storage: typeof import('../lib/server/classroom-storage');
let lifecycle: typeof import('../lib/server/classroom-lifecycle');
beforeAll(async () => {
  Object.assign(process.env, settings);
  ({ runClassroomGenerationJob: run } = await import('../lib/server/classroom-job-runner'));
  store = await import('../lib/server/classroom-job-store');
  storage = await import('../lib/server/classroom-storage');
  lifecycle = await import('../lib/server/classroom-lifecycle');
}, 60_000);
afterAll(async () => {
  for (const [name, value] of before) if (value === undefined) delete process.env[name]; else process.env[name] = value;
  await fs.rm(root, { recursive: true, force: true });
});
beforeEach(() => { model.calls.length = 0; });

/** A refusal in the words of DeepSteam's gateway (integration/model_failures.py). */
const refused = (status: number, error: object = {}) => new APICallError({ message: 'refused', url: 'http://localhost', requestBodyValues: {}, statusCode: status,
  isRetryable: status === 429 || status >= 500, responseBody: JSON.stringify({ error: { status, retryable: true, ...error } }) });
const empty = () => refused(429, { code: 'model_rate_or_quota_limit', retryable: false });

const text = (id: string, top: number, size: number, words: string) => ({ id, type: 'text', left: 60, top, width: 880, height: 80,
  content: `<p style="font-size:${size}px">${words}</p>`, defaultFontName: '', defaultColor: '#333333' });
const outline = (id: string, title: string) => ({ id, type: 'slide', title, description: title, keyPoints: [`${title}的要点`], order: 1 });
const plan = { languageDirective: '中文', courseTitle: '血红蛋白', outlines: [outline('s1', '亚基'), outline('s2', '曲线'), outline('s3', '应用')] };
const topic = (user: string) => ['亚基', '曲线', '应用'].find(title => user.includes(`${title}的要点`))!;
const good = (step: string, user: string): unknown => step === 'outline' ? plan
  : step === 'page' ? { background: { type: 'solid', color: '#ffffff' }, elements: [text('t1', 60, 32, topic(user)), text('t2', 160, 24, `${topic(user)}：先从图上读出氧分压。`)] }
  : step === 'quiz' ? [{ id: 'q1', type: 'single', question: '几个亚基？', options: [{ label: '四个', value: 'A' }, { label: '两个', value: 'B' }], answer: ['A'], analysis: '见讲义。' }]
  : step === 'narration' ? [{ type: 'text', content: '看这一页。' }, ...[...new Set(user.match(/\btext_[\w-]{8}(?![\w-])/g))].slice(1, 2)
    .map(elementId => ({ type: 'action', name: 'spotlight', params: { elementId } }))]
  : { problems: [], missing: [], gaps: [] };
const asked = () => { const counts: Partial<Record<Step, number>> = {}; for (const { step } of model.calls) counts[step as Step] = (counts[step as Step] ?? 0) + 1; return counts; };

const input = { requirement: '讲血红蛋白', pdfContent: { text: '血红蛋白有四个亚基。氧解离曲线呈 S 形。', images: [] } };
const start = async (id: string) => { const job = await store.createClassroomGenerationJob(id, input); await run(id, input, '', {}, job.execution!.attemptId); return (await store.readClassroomGenerationJob(id))!; };
const goOn = async (id: string, from: string) => { const next = await store.retryClassroomGenerationJob(id, from); await run(id, next.input!, '', {}, next.job.execution!.attemptId); return (await store.readClassroomGenerationJob(id))!; };
const scenesOf = async (job: Awaited<ReturnType<typeof start>>) => (await storage.readClassroom(job.result!.classroomId))!.scenes;
const kept = () => fs.readdir(jobs).then(names => names.filter(name => name.endsWith('.replies.jsonl')));

describe('the pauses of a lesson', () => {
  const pauses = async (error: Error, times: number) => {
    const slept: number[] = []; let calls = 0;
    const done = await withGenerationRetry(async () => { if (calls++ < times) throw error; return 'written'; },
      { label: 'x', waits: LESSON_WAITS, random: () => 0, sleep: async ms => { slept.push(ms); } }).catch(() => 'given up');
    return { slept, done };
  };
  it('outlast a limit per minute and a service that is away for a minute or two', async () => {
    expect(await pauses(refused(429), 3)).toEqual({ slept: [8000, 25000, 30000], done: 'written' });
    const { slept, done } = await pauses(refused(503), 7);
    expect([slept.length, done]).toEqual([7, 'written']);
    expect(slept.reduce((sum, ms) => sum + ms, 0)).toBeGreaterThan(120_000);
    expect((await pauses(refused(429), 99)).done).toBe('given up');
  });
  it('are as long as the service says, but a lesson does not wait for hours', async () => {
    expect((await pauses(refused(429, { retry_after_ms: 200_000 }), 1)).slept).toEqual([200_000]);
    expect(await pauses(refused(429, { retry_after_ms: 3_600_000 }), 1)).toEqual({ slept: [], done: 'given up' });
  });
  it('are not made for an empty account or a refused key', async () => {
    expect(await pauses(empty(), 1)).toEqual({ slept: [], done: 'given up' });
    expect(await pauses(refused(401, { retryable: false }), 1)).toEqual({ slept: [], done: 'given up' });
  });
});

describe('the plan of a lesson', { timeout: 30_000 }, () => {
  it.each([
    ['is no plan', { text: '好的，我先想一想。', finishReason: 'stop' }, 'not a usable outline'],
    ['is empty', { text: '', finishReason: 'stop' }, 'not a usable outline'],
    ['is cut off', { text: JSON.stringify(plan).slice(0, 190), finishReason: 'length' }, 'cut off at the output limit'],
  ])('is asked for again when the answer %s', async (name, first, words) => {
    let outlines = 0;
    model.answer = (step, user) => step === 'outline' && !outlines++ ? first : good(step, user);
    const job = await start(`plan-${name.replaceAll(' ', '-')}`);
    expect((await scenesOf(job)).map(scene => scene.title).slice(0, 3)).toEqual(['亚基', '曲线', '应用']);
    const questions = model.calls.filter(call => call.step === 'outline').map(call => call.user);
    expect([questions.length, questions[0].includes(words), questions[1].includes(words)]).toEqual([2, false, true]);
  });
  it('that is cut off every time ends the lesson with the reason', async () => {
    model.answer = step => step === 'outline' ? { text: JSON.stringify(plan).slice(0, 190), finishReason: 'length' } : null;
    const job = await start('plan-too-long');
    expect([job.status, asked()]).toEqual(['failed', { outline: 3 }]);
    expect(job.error).toMatch(/^The plan of this lesson is longer than the selected model can write/);
  });
});

describe('a lesson that stopped', { timeout: 30_000 }, () => {
  it('goes on where it stopped, and the narration points at the elements of today', async () => {
    let narrations = 0;
    model.answer = (step, user) => step === 'narration' && ++narrations > 1 ? empty() : good(step, user);
    const failed = await start('stopped');
    expect(failed.status).toBe('failed');
    const first = asked();
    expect(await kept()).toEqual(['stopped.replies.jsonl']);
    // The computer went off in the middle of a line.
    await fs.appendFile(path.join(jobs, 'stopped.replies.jsonl'), '\n{"key":"abc","tex');
    model.calls.length = 0; model.answer = good;
    const job = await goOn('stopped', failed.execution!.attemptId);
    expect(job.status).toBe('succeeded');
    const second = asked();
    expect(second.outline).toBeUndefined();
    expect((first.page ?? 0) + (second.page ?? 0)).toBe(3);
    expect(second.narration).toBe(3);
    for (const scene of (await scenesOf(job)).filter(scene => scene.type === 'slide')) {
      const spotlight = scene.actions!.find(action => action.type === 'spotlight') as { elementId: string };
      expect((scene.content as { canvas: { elements: Array<{ id: string }> } }).canvas.elements[1].id).toBe(spotlight.elementId);
    }
    expect(await kept()).toEqual([]);
  });
  it('because the model wrote nothing usable is asked anew', async () => {
    model.answer = step => step === 'outline' ? { text: '好的。', finishReason: 'stop' } : null;
    const failed = await start('useless');
    expect([failed.status, failed.error]).toEqual(['failed', 'Failed to parse scene outlines response']);
    expect(await kept()).toEqual([]);
    model.calls.length = 0; model.answer = good;
    expect((await goOn('useless', failed.execution!.attemptId)).status).toBe('succeeded');
    expect(asked().outline).toBe(1);
  });
  it('and is deleted leaves nothing of what was written', async () => {
    model.answer = (step, user) => step === 'page' ? empty() : good(step, user);
    await start('deleted');
    expect(await kept()).toEqual(['deleted.replies.jsonl']);
    await lifecycle.deleteClassroomGenerationJob('deleted');
    expect((await fs.readdir(jobs)).filter(name => name.startsWith('deleted'))).toEqual([]);
  });
});

describe('a lesson that is told as finished', { timeout: 30_000 }, () => {
  it('does not keep the source for another attempt', async () => {
    model.answer = () => empty();
    const failed = await start('source');
    expect(failed.recovery?.input.pdfContent?.text).toBe(input.pdfContent.text);
    model.answer = good;
    const finished = await goOn('source', failed.execution!.attemptId);
    expect(finished.status).toBe('succeeded');
    expect(finished).not.toHaveProperty('recovery');
  });

  it('says that it has no quiz, and how many pages show only their points', async () => {
    model.answer = (step, user) => step === 'quiz' || (step === 'page' && topic(user) === '曲线') ? { text: '抱歉。', finishReason: 'stop' } : good(step, user);
    const job = await start('bare');
    expect(job.status).toBe('succeeded');
    expect(job.result!.warning).toBe('The model wrote no usable quiz for this lesson, so it ends without one.; '
      + 'Pages that show only their key points, because the model did not write them in full: 1.');
  });
});

describe('the state of a lesson on the disk', { timeout: 30_000 }, () => {
  it('that is hours old after the computer slept does not end a lesson that is still at work', async () => {
    let slept: Promise<unknown> | undefined;
    const file = path.join(jobs, 'slept.json');
    model.answer = (step, user) => {
      slept ??= (async () => {
        const job = JSON.parse(await fs.readFile(file, 'utf8'));
        job.execution.heartbeatAt = new Date(Date.now() - 3 * 3600_000).toISOString();
        await fs.writeFile(file, JSON.stringify(job));
        return store.readClassroomGenerationJob('slept');
      })();
      return good(step, user);
    };
    const job = await start('slept');
    expect(await slept).toMatchObject({ status: 'running' });
    expect(job.status).toBe('succeeded');
    // Nobody is at work on this one any more.
    const left = await store.createClassroomGenerationJob('left', input);
    await fs.writeFile(path.join(jobs, 'left.json'), JSON.stringify({ ...left, execution: { ...left.execution, heartbeatAt: new Date(0).toISOString() } }));
    expect((await store.readClassroomGenerationJob('left'))!.status).toBe('interrupted');
  });
  it('is written although a virus scanner holds the file for a moment', async () => {
    const real = fs.rename; let held = 3;
    const rename = vi.spyOn(fs, 'rename').mockImplementation(async (from, to) => {
      if (held-- > 0) throw Object.assign(new Error('operation not permitted'), { code: 'EPERM', errno: -1 });
      return real(from, to);
    });
    try {
      const file = path.join(root, 'held', 'state.json');
      await storage.writeJsonFileAtomic(file, { page: 2 });
      expect(JSON.parse(await fs.readFile(file, 'utf8'))).toEqual({ page: 2 });
      expect(rename).toHaveBeenCalledTimes(4);
      held = 99;
      await expect(storage.writeJsonFileAtomic(file, { page: 3 })).rejects.toThrow('operation not permitted');
      expect(await fs.readdir(path.dirname(file))).toEqual(['state.json']);
    } finally { rename.mockRestore(); }
  });
});
