// A learner keeps chatting while a build or test run works in the background.
// When a job of the open conversation finishes, a short notice appears beside
// the chat; jobs of other conversations, or ones the learner stopped, do not
// interrupt. A job that was running when the app closed reads as stopped.
//
// The shipped integration/frontend/background_jobs.js runs against a minimal
// hooks runtime (useState/useRef/useEffect) so this needs no browser build;
// tests/background-jobs.test.cjs covers the same file with the real React.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const source = readFileSync(path.join(root, 'integration/frontend/background_jobs.js'), 'utf8');
const load = Function('setTimeout', 'clearTimeout',
  source + '\nreturn {createBackgroundJobs, jobsFinishedInSession};');

function hooksRuntime() {
  const slots = [];
  let index = 0, dirty = false, queue = [];
  const React = {
    Fragment: 'Fragment',
    createElement: (type, props, ...children) => ({ type, props: props || {}, children: children.flat(Infinity) }),
    useState(initial) {
      const i = index++;
      if (!(i in slots)) slots[i] = { value: typeof initial === 'function' ? initial() : initial };
      const slot = slots[i];
      return [slot.value, next => {
        const value = typeof next === 'function' ? next(slot.value) : next;
        if (value !== slot.value) { slot.value = value; dirty = true; }
      }];
    },
    useRef(initial) {
      const i = index++;
      if (!(i in slots)) slots[i] = { current: initial };
      return slots[i];
    },
    useEffect(effect, deps) {
      const i = index++;
      const previous = slots[i];
      if (!previous || !deps || deps.some((value, k) => value !== previous.deps[k])) {
        queue.push(() => { previous?.cleanup?.(); slots[i] = { deps, cleanup: effect() }; });
      }
    },
  };
  return {
    React,
    render(Component, props) {
      let tree;
      for (let round = 0; round < 20; round++) {
        index = 0; dirty = false;
        tree = Component(props);
        const effects = queue; queue = [];
        for (const run of effects) run();
        if (!dirty) return tree;
      }
      throw new Error('render loop');
    },
    unmount() { for (const slot of slots) slot?.cleanup?.(); },
  };
}

const nodes = tree => tree == null || tree === false ? [] : typeof tree !== 'object' ? []
  : [tree, ...(tree.children || []).flatMap(nodes)];
const text = tree => tree == null || tree === false ? '' : typeof tree !== 'object' ? String(tree)
  : (tree.children || []).map(text).join('');
const find = (tree, key) => nodes(tree).find(node => node.props && key in node.props);

async function monitor({ lang = 'en', polls }) {
  const runtime = hooksRuntime();
  const timers = new Set();
  globalThis.document = { documentElement: { lang }, hidden: false, addEventListener() {}, removeEventListener() {} };
  let n = 0;
  const api = { async O1() { const value = polls[Math.min(n, polls.length - 1)]; n++; return structuredClone(value); },
    RL: body => ({ method: 'POST', body: JSON.stringify(body) }) };
  const { createBackgroundJobs } = load(fn => { timers.add(fn); return fn; }, fn => timers.delete(fn));
  const Jobs = createBackgroundJobs(runtime.React, null, api, en => en, () => null);
  const props = { sessionId: 'chat-1' };
  let tree = runtime.render(Jobs, props);
  const settle = async () => {
    for (let i = 0; i < 5; i++) await new Promise(resolve => setImmediate(resolve));
    tree = runtime.render(Jobs, props);
    return tree;
  };
  await settle();
  return {
    get tree() { return tree; },
    async poll() { const [next] = timers; timers.delete(next); next(); return settle(); },
    async click(node) { node.props.onClick(); return settle(); },
    async select(sessionId) { props.sessionId = sessionId; return settle(); },
    close() { runtime.unmount(); delete globalThis.document; },
  };
}

const job = (id, session_id, status, extra = {}) => ({ id, session_id, status, job_id: 'pwsh-' + id.slice(-1),
  label: 'PowerShell · pytest', run_id: 'run-1', can_cancel: status === 'running', started_at: 1000, preview: '',
  output_bytes: 0, ...extra });

test('journey: a test run finishes while the learner keeps chatting — one short notice beside the chat', async () => {
  const m = await monitor({ polls: [
    { jobs: [job('job-A', 'chat-1', 'running'), job('job-B', 'chat-2', 'running')] },
    { jobs: [job('job-A', 'chat-1', 'completed', { preview: '12 passed' }), job('job-B', 'chat-2', 'completed')] },
  ] });
  try {
    assert.equal(find(m.tree, 'data-job-notice'), undefined);
    await m.poll();
    const notice = find(m.tree, 'data-job-notice');
    assert.equal(notice.props['data-job-notice'], 'job-A', 'only the open conversation is notified');
    assert.equal(notice.props.role, 'status');
    assert.equal(text(notice).replace('×', ''), 'Background job finished: PowerShell · pytest · pwsh-A · 12 passed');
    const dismiss = nodes(notice).find(node => node.type === 'button');
    assert.equal(dismiss.props.type, 'button', 'never submits the composer');
    await m.click(dismiss);
    assert.equal(find(m.tree, 'data-job-notice'), undefined);
    await m.poll();
    assert.equal(find(m.tree, 'data-job-notice'), undefined, 'announced once');
  } finally { m.close(); }
});

test('journey: switching to another chat hides the first chat\'s notice; Chinese copy is localised', async () => {
  const m = await monitor({ lang: 'zh-CN', polls: [
    { jobs: [job('job-A', 'chat-1', 'running')] },
    { jobs: [job('job-A', 'chat-1', 'failed', { exit_code: 3 })] },
  ] });
  try {
    await m.poll();
    const notice = text(find(m.tree, 'data-job-notice'));
    assert.match(notice, /后台任务未完成：PowerShell · pytest · pwsh-A · 退出码 3/);
    await m.select('chat-2');
    assert.equal(find(m.tree, 'data-job-notice'), undefined);
  } finally { m.close(); }
});

test('a job the learner stopped, or one already finished on first load, is not news', async () => {
  const m = await monitor({ polls: [
    { jobs: [job('job-A', 'chat-1', 'completed'), job('job-B', 'chat-1', 'running')] },
    { jobs: [job('job-A', 'chat-1', 'completed'), job('job-B', 'chat-1', 'killed')] },
  ] });
  try {
    await m.poll();
    assert.equal(find(m.tree, 'data-job-notice'), undefined);
  } finally { m.close(); }
});

test('a job that was running when the app closed reads as stopped, not as a live job', () => {
  const { jobsFinishedInSession } = load(setTimeout, clearTimeout);
  const restored = job('job-C', 'chat-1', 'killed', { interrupted: true, restored: true, can_cancel: false });
  assert.deepEqual(jobsFinishedInSession(new Map([['job-C', true]]), [restored], 'chat-1'), []);
  assert.deepEqual(jobsFinishedInSession(null, [job('job-D', 'chat-1', 'completed')], 'chat-1'), [],
    'nothing is announced before a first poll');
  assert.ok(source.includes("t('Stopped when the app closed','应用关闭时已停止')"));
});
