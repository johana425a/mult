/** What the teaching tools return to the model. Offline: no model or network. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { register } from 'node:module';

register('./support/deepseek_stub_hooks.mjs', import.meta.url);
const { installSurfaceTools } = await import('../surface_tools.mjs');

test('A page of the conversation never ends inside a character', async () => {
  const tools = new Map();
  await installSurfaceTools({ on() {}, effect: fn => fn(), tools: { register: spec => tools.set(spec.name, spec) } },
    { context: () => ({ interaction: { history } }) });
  const history = '设' + '𝑥😀'.repeat(1500);
  for (const limit of [1000, 1001]) {
    const pages = [];
    for (let offset = 0; offset !== null;) {
      const page = tools.get('read_surface_context').execute({ section: 'history', offset, limit }, { agent: { id: 'a' } });
      assert.equal(page.text, page.text.toWellFormed());
      assert.equal(page.complete, page.next_offset === null);
      pages.push(page.text);
      offset = page.next_offset;
    }
    assert.equal(pages.join(''), history);
  }
});
