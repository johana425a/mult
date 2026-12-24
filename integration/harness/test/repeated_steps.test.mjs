import assert from 'node:assert/strict';
import test from 'node:test';
import { END_AFTER, END_TRIES_AFTER, installRepeatedSteps, REPEATS, TELL_AFTER } from '../repeated_steps.mjs';

/** One agent whose steps are lists of calls: [name, arguments, text, isError]. */
function loop() {
  const hooks = {}, agent = { id: 'a' };
  installRepeatedSteps({ on: (event, listener) => { hooks[event] = listener; } });
  let turn = 1;
  return {
    nextTurn: () => { turn += 1; },
    async step(...calls) {
      await hooks['agent/pre-step']({ agent, turn }, async () => ({ kind: 'enter' }));
      const texts = [];
      for (const [name, args, text, isError = false] of calls) {
        if (text === undefined) { hooks['tools/result']({ agent, name, arguments: args }, { content: [], isError: true }); continue; }
        const result = { content: [{ type: 'text', text }], isError }, exec = { agent, name, arguments: args };
        const decision = await hooks['tools/post-execute'](exec, result, async () => ({ kind: 'accept' }));
        hooks['tools/result'](exec, { ...result, ...(decision.content ? { content: decision.content } : {}) });
        texts.push((decision.content ?? result.content)[0].text);
      }
      return texts;
    },
  };
}
const ends = error => error.code === REPEATS && error.failure.code === REPEATS;

test('the same failing call is pointed out to the model, then ends the answer', async () => {
  const run = loop();
  for (let i = 1; i <= END_AFTER + 1; i++) { // The first one was new.
    const [text] = await run.step(['invoke_surface_tool', { name: 'nothing' }, `Unknown tool. trace 6f0c1b9e-1111-4222-8333-${String(i).padStart(12, '0')}`, true]);
    assert.equal(text.includes('brought nothing new'), i >= TELL_AFTER, `step ${i}`);
  }
  await assert.rejects(run.step(), ends);
  run.nextTurn();
  await run.step(['invoke_surface_tool', { name: 'nothing' }, 'Unknown tool.', true]);
});

test('calls that take turns, or fail in ever other words, are a circle too', async () => {
  const run = loop();
  await run.step(['glob', { pattern: '*' }, 'a.md'], ['read', { file_path: 'a.md' }, 'text']);
  for (let i = 0; i < END_AFTER; i++) await run.step(i % 2 ? ['glob', { pattern: '*' }, 'a.md'] : ['read', { file_path: 'a.md' }, 'text']);
  await assert.rejects(run.step(), ends);
  const other = loop();
  for (let i = 0; i < END_TRIES_AFTER; i++) await other.step(['read', { file_path: `${i}.md` }, `no such file ${i}`, true]);
  await assert.rejects(other.step(), ends);
});

test('a window that is looked at again and again without a change is a circle', async () => {
  const run = loop(), id = i => 's' + i.toString(16).padStart(8, '0');
  const look = (i, note = '') => ['cua_driver_native__get_window_state', { pid: 7, window_id: 9 }, `pid=7 snapshot_id=${id(i)}\n- [0] Edit "Note" [value="${note}"]\nInvalidated snapshots ${id(i - 1)}`];
  const click = i => ['cua_driver_native__click', { pid: 7, window_id: 9, element_token: id(i) + ':0' }, 'Sent, effect not verified'];
  // A window that changes is work.
  for (let i = 1; i < 200; i++) await run.step(look(i, 'line ' + i));
  await run.step(look(200)); await run.step(click(200));
  for (let i = 0; i < END_TRIES_AFTER; i++) {
    const [text] = await run.step(i % 2 ? click(200 + i) : look(201 + i));
    assert.equal(text.includes('brought nothing new'), i % 2 === 0 && i + 1 >= END_AFTER, `step ${i}`);
  }
  await assert.rejects(run.step(), ends);
});

test('a call that broke off before it had a result counts as well', async () => {
  const run = loop();
  for (let i = 0; i <= END_AFTER; i++) await run.step(['read', { file_path: 'a.md' }]);
  await assert.rejects(run.step(), ends);
});

test('work that gets on is never ended, however long it takes', async () => {
  const run = loop();
  for (let page = 0; page < 400; page++) assert.deepEqual(await run.step(['read_document', { page }, `page ${page}`]), [`page ${page}`]);
  // The same command after each correction, with the same complaint.
  for (let i = 0; i < 40; i++) {
    await run.step(['edit', { text: i }, `changed ${i}`]);
    await run.step(['pwsh', { command: 'python check.py' }, 'still wrong', true]);
  }
  // The state of a long reading, asked for many times.
  for (let i = 0; i < 60; i++) await run.step(['document_queue', {}, 'reading']);
  // The same key again and again turns the pages of a window.
  for (let i = 0; i < 30; i++) assert.deepEqual(await run.step(['cua_driver_native__press_key', { key: 'pagedown' }, 'done']), ['done']);
  // Many calls beside each other are one step.
  await run.step(...Array.from({ length: 50 }, (_, i) => ['read', { file_path: `${i}` }, 'no such file', true]));
  await run.step(['read', { file_path: 'x' }, 'found']);
});
