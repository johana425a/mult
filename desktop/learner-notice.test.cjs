'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { createLearnerNotice, TITLE_LENGTH, TEXT_LENGTH } = require('./learner-notice.cjs');

function fixture({ visible = true, minimized = false, focused = false, destroyed = false, tray = true } = {}) {
  const shown = [], flashes = [];
  const window = { isDestroyed: () => destroyed, isVisible: () => visible, isMinimized: () => minimized,
    isFocused: () => focused, flashFrame: value => flashes.push(value) };
  const notice = createLearnerNotice({ getWindow: () => window,
    getTray: () => (tray ? { displayBalloon: value => shown.push(value) } : null) });
  return { notice, shown, flashes };
}

test('a learner who looks at DeepSteam gets no message from Windows', () => {
  const f = fixture({ focused: true });
  assert.equal(f.notice({ title: 'DeepSteam', text: 'due' }), false);
  assert.deepEqual([f.shown, f.flashes], [[], []]);
});

test('a window in the tray, minimised or behind another one gets a message', () => {
  for (const [state, flashes] of [[{ visible: false }, []], [{ minimized: true, focused: true }, [true]], [{}, [true]]]) {
    const f = fixture(state);
    assert.equal(f.notice({ title: 'DeepSteam', text: 'Your task is due.' }), true);
    assert.deepEqual(f.shown, [{ iconType: 'info', title: 'DeepSteam', content: 'Your task is due.' }]);
    assert.deepEqual(f.flashes, flashes);
  }
});

test('a text that Windows would cut ends visibly, and nothing else is accepted', () => {
  const f = fixture();
  f.notice({ title: 't'.repeat(200), text: `${'x'.repeat(TEXT_LENGTH - 2)}\u{1F600}${'y'.repeat(50)}` });
  assert.equal(f.shown[0].title.length, TITLE_LENGTH);
  assert.ok(f.shown[0].content.length <= TEXT_LENGTH);
  assert.match(f.shown[0].content, /x…$/);
  for (const message of [null, 'text', {}, { text: 5 }, { text: ' \n ' }]) assert.equal(f.notice(message), false);
  assert.equal(f.shown.length, 1);
});

test('no tray and no window are no error', () => {
  assert.equal(fixture({ tray: false }).notice({ text: 'due' }), true);
  assert.equal(fixture({ destroyed: true }).notice({ text: 'due' }), false);
  assert.equal(createLearnerNotice({ getWindow: () => null, getTray: () => null })({ text: 'due' }), false);
});
