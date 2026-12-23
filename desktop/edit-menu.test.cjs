'use strict';

const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const { test } = require('node:test');
const { attachEditMenu, editMenuItems } = require('./edit-menu.cjs');
const { isExternalPage } = require('./policy.cjs');
const locales = require('./startup-locales.json');
const { shellCopy } = require('./startup-copy.cjs');

const words = shellCopy('zh');
const items = (params) => editMenuItems(params, words, { isExternalPage, copyImage() {}, copyLink() {} });
const labels = (params) => items(params).map((item) => item.label).filter(Boolean);

test('text fields offer cut, copy, paste and select all', () => {
  const shown = items({ isEditable: true, editFlags: { canPaste: true, canSelectAll: true } });
  assert.deepEqual(shown.map((item) => [item.role, item.enabled]).filter(([role]) => role), [['cut', false], ['copy', false], ['paste', true], ['selectAll', true]]);
  assert.deepEqual(labels({ isEditable: true }), ['剪切', '复制', '粘贴', '全选']);
});

test('selected text, a picture and an outside link can be copied, an empty place shows no menu', () => {
  assert.deepEqual(labels({ selectionText: '细胞' }), ['复制']);
  assert.deepEqual(labels({ mediaType: 'image', hasImageContents: true }), ['复制图片']);
  assert.deepEqual(labels({ linkURL: 'https://example.com/a' }), ['复制链接']);
  assert.deepEqual(labels({ linkURL: 'deepsteam://app/chat', selectionText: '  ' }), []);
});

test('the menu opens in its own window and copies what was pointed at', () => {
  const contents = Object.assign(new EventEmitter(), { isDestroyed: () => false, copyImageAt: (x, y) => { contents.copied = [x, y]; } });
  const window = { webContents: contents };
  const shown = [];
  const written = [];
  const Menu = { buildFromTemplate: (template) => ({ popup: (options) => shown.push({ template, options }) }) };
  attachEditMenu(window, { Menu, clipboard: { writeText: (value) => written.push(value) }, isExternalPage, words: () => words });
  contents.emit('context-menu', {}, { x: 1, y: 2 });
  assert.equal(shown.length, 0);
  contents.emit('context-menu', {}, { x: 3, y: 4, mediaType: 'image', hasImageContents: true, linkURL: 'https://example.com/a' });
  assert.equal(shown[0].options.window, window);
  shown[0].template.forEach((item) => item.click());
  assert.deepEqual(contents.copied, [3, 4]);
  assert.deepEqual(written, ['https://example.com/a']);
});

test('every language has the words of the menu', () => {
  for (const language of Object.keys(locales)) for (const key of ['editCut', 'editCopy', 'editPaste', 'editSelectAll', 'editCopyImage', 'editCopyLink']) {
    assert.ok(shellCopy(language)[key], `${language} ${key}`);
    if (language !== 'en' && !['pt', 'es'].includes(language)) assert.notEqual(shellCopy(language)[key], shellCopy('en')[key], `${language} ${key}`);
  }
});
