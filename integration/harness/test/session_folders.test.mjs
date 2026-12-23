/** Stored conversations after the app's data has moved (ADR 0108). The official
 * session store runs for real; the conversations are synthetic. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { appendFile, mkdir, mkdtemp, readFile, readdir, rename, rm, utimes, writeFile } from 'node:fs/promises';
import { basename, dirname, join } from 'node:path';
import { tmpdir } from 'node:os';
import { Context } from '@deepseek-ai/cordis';
import SessionStore from '@deepseek-ai/dsh-session';
import SessionJsonl from '@deepseek-ai/dsh-session-persistence-jsonl';
import { conversationFolder, directoryFolder, putConversationsInPlace } from '../session_folders.mjs';

const quiet = { warn() {} };
/** The store takes a working directory only in the form of its own system. */
const windows = process.platform === 'win32';
const folder = path => windows ? 'D:' + path.replaceAll('/', '\\') : path;
const profile = () => mkdtemp(join(process.env.DEEPSTEAM_HARNESS_TEST_ROOT || tmpdir(), 'session-folders-'));
async function withStore(root, use) {
  const ctx = new Context();
  try {
    await ctx.plugin(SessionStore);
    await ctx.plugin(SessionJsonl, { root, compression: 'none' });
    return await use(ctx.sessionPersistence);
  } finally { await ctx.fiber.dispose(); }
}
async function keep(root, ...conversations) {
  await withStore(root, async store => {
    for (const [id, cwd] of conversations) {
      const handle = await store.create({ version: 4, id, createdAt: 1, ...(cwd === undefined ? {} : { cwd }), isSeeded: false, delegationDepth: 0 });
      await handle.flush(); await handle.close();
    }
  });
}
const listed = root => withStore(root, async store => (await store.list()).map(item => item.header.id).sort());
const logOf = (root, id, cwd) => join(root, directoryFolder(cwd), conversationFolder(id), 'session.v4.jsonl');
/** What the first launch of a new version does: the paths inside the files follow, the folders keep their names. */
async function moveData(root, id, from, to) {
  const path = logOf(root, id, from), text = await readFile(path, 'utf8');
  await writeFile(path, text.replace(JSON.stringify(from), JSON.stringify(to)));
}

test('the names are the ones that the store writes itself', async () => {
  const root = join(await profile(), 'sessions');
  const folders = [undefined, ...['/', '/DeepSteam/data', '/DeepSteam/data/', '/home/a~b c/生化讲义', '/-start', '/' + '长'.repeat(80) + '/x',
    '/emoji 😀/\ud800', '/...', '/a//b:c'].map(folder), ...windows ? ['d:/DeepSteam/data', '\\\\server\\share\\notes'] : ['/a\\b']];
  const ids = ['.', '..', 'workspace-1', 'a/b', '~', 'ß'];
  const all = [...folders.map((cwd, at) => ['folder-' + at, cwd]), ...ids.map(id => [id, folder('/ids')])];
  await keep(root, ...all);
  for (const [id, cwd] of all) assert.match(await readFile(logOf(root, id, cwd), 'utf8'), /^\{"type":"session"/, `${id} in ${cwd}`);
  assert.deepEqual(await putConversationsInPlace(root, quiet), { moved: [], aside: [], failed: [] });
  assert.equal(directoryFolder('D:\\DeepSteam-r11.7\\我的 笔记'), '--D-DeepSteam-r11.7-~6211~7684~0020~7B14~8BB0--');
  assert.equal(directoryFolder('\\\\server\\share'), '--server-share--');
});

test('conversations whose folder kept its earlier name are found again after a move', async () => {
  const root = join(await profile(), 'sessions'), elsewhere = folder('/notes');
  const from = folder('/DeepSteam-r11.7/data/outputs/ws_1'), to = folder('/DeepSteam/data/outputs/ws_1');
  await keep(root, ['one', from], ['two', from], ['elsewhere', elsewhere], ['nowhere', undefined]);
  await moveData(root, 'one', from, to); await moveData(root, 'two', from, to);
  await assert.rejects(listed(root), /corrupt session log/, 'this is what kept the Host from starting');

  const said = [];
  const { moved, aside, failed } = await putConversationsInPlace(root, { warn: line => said.push(line) });
  assert.deepEqual([moved.length, aside, failed], [2, [], []]); assert.match(said.join(), /2 stored conversation/);
  assert.deepEqual(await listed(root), ['elsewhere', 'nowhere', 'one', 'two']);
  assert.deepEqual((await readdir(root)).sort(), [directoryFolder(to), directoryFolder(elsewhere), '_no-cwd'].sort(), 'the empty folder is gone');
  assert.deepEqual((await putConversationsInPlace(root, quiet)).moved, [], 'the second start has nothing to do');
});

test('a move that stopped halfway goes on, and a folder without a conversation gives way', async () => {
  const root = join(await profile(), 'sessions'), from = folder('/old/ws'), to = folder('/new/ws');
  await keep(root, ['one', from], ['two', from]);
  await moveData(root, 'one', from, to); await moveData(root, 'two', from, to);
  await mkdir(join(root, directoryFolder(to), 'two'), { recursive: true });
  await writeFile(join(root, directoryFolder(to), 'two', 'session.lock'), '');
  await rename(join(root, directoryFolder(from), 'one'), join(root, directoryFolder(to), 'one'));
  const { moved, aside } = await putConversationsInPlace(root, quiet);
  assert.deepEqual([moved.map(item => basename(item.to)), aside.map(item => item.reason)], [['two'], ['in_the_way']]);
  assert.deepEqual(await listed(root), ['one', 'two']);
});

test('no single record keeps the store from starting, and none is deleted', async () => {
  const root = join(await profile(), 'sessions'), cwd = folder('/work'), project = join(root, directoryFolder(cwd));
  const spoil = {
    retired: line => ({ ...line, sandboxMode: 'read-only' }),
    'other-version': line => ({ ...line, version: 3 }),
    nameless: line => ({ ...line, id: '' }),
  };
  await keep(root, ['good', cwd], ['packed', cwd], ...Object.keys(spoil).map(id => [id, cwd]));
  for (const [id, change] of Object.entries(spoil)) {
    const path = logOf(root, id, cwd);
    await writeFile(path, JSON.stringify(change(JSON.parse((await readFile(path, 'utf8')).split('\n')[0]))) + '\n');
    await assert.rejects(listed(root), undefined, `${id} stops the store`);
    const { aside } = await putConversationsInPlace(root, quiet);
    assert.equal(aside.length, 1, id); assert.ok((await readFile(join(aside[0].to, 'session.v4.jsonl'), 'utf8')).length);
    assert.ok((await listed(root)).includes('good'));
  }
  await rename(logOf(root, 'packed', cwd), join(project, 'packed', 'session.v4.jsonl.zstd'));
  await writeFile(join(project, 'flat.jsonl'), '{}\n');
  await assert.rejects(listed(root), /flat-file layout/);
  assert.deepEqual((await putConversationsInPlace(root, quiet)).aside.map(item => item.reason).sort(), ['old_layout', 'packed']);
  assert.deepEqual(await listed(root), ['good']);
});

test('of two copies of a conversation the one in use stays', async () => {
  const root = join(await profile(), 'sessions');
  const first = folder('/first'), second = folder('/second'), older = logOf(root, 'one', first), newer = logOf(root, 'one', second);
  await keep(root, ['one', first]); await mkdir(dirname(newer), { recursive: true });
  await writeFile(newer, (await readFile(older, 'utf8')).replace(JSON.stringify(first), JSON.stringify(second))); await utimes(older, 10, 10);
  await assert.rejects(listed(root), /duplicate/);
  const { aside } = await putConversationsInPlace(root, quiet);
  assert.deepEqual(aside.map(item => [item.from, item.reason]), [[dirname(older), 'second_copy']]);
  assert.deepEqual(await withStore(root, async store => (await store.list()).map(item => item.header.cwd)), [second]);
});

test('what the store passes over by itself stays where it is', async () => {
  const root = join(await profile(), 'sessions'), cwd = folder('/work'), project = join(root, directoryFolder(cwd));
  assert.deepEqual(await putConversationsInPlace(root, quiet), { moved: [], aside: [], failed: [] }, 'a first start has no folder yet');
  await keep(root, ['good', cwd]);
  for (const [name, text] of [['cut', '{"type":"session","vers'], ['empty', ''], ['words', 'not a record\n'],
    ['homeless', '{"type":"session","version":4,"id":"homeless","createdAt":1,"cwd":"","isSeeded":false,"delegationDepth":0}\n']]) {
    await mkdir(join(project, name)); await writeFile(join(project, name, 'session.v4.jsonl'), text);
  }
  await writeFile(join(project, 'readme.txt'), 'a note'); await appendFile(join(root, 'loose.txt'), 'a note');
  const before = (await readdir(project)).sort();
  assert.deepEqual(await putConversationsInPlace(root, quiet), { moved: [], aside: [], failed: [] });
  assert.deepEqual((await readdir(project)).sort(), before); assert.deepEqual(await listed(root), ['good']);
  await rm(root, { recursive: true });
});
