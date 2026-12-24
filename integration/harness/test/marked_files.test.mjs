import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Context } from '@deepseek-ai/cordis';
import MarkedFiles from '../marked_files.mjs';

test('a table that Excel saved keeps the mark by which Excel reads it as UTF-8', async t => {
  const cwd = await mkdtemp(join(tmpdir(), 'marked-')), ctx = new Context();
  t.after(() => rm(cwd, { recursive: true, force: true }));
  await ctx.plugin(MarkedFiles, { cwd });
  const at = name => ctx.fs.resolve(name, { cwd }), text = name => readFile(join(cwd, name), 'utf8');
  const change = { oldString: '小明,90', newString: '小明,95', replaceAll: false };

  await writeFile(join(cwd, 'excel.csv'), '\uFEFF姓名,分数\r\n小明,90\r\n');
  const table = await at('excel.csv');
  const { version } = await ctx.fs.editText(table, change);
  assert.equal(await text('excel.csv'), '\uFEFF姓名,分数\r\n小明,95\r\n');
  // The version belongs to the file as it is now: the next change is not refused as outdated.
  const next = await ctx.fs.editText(table, { oldString: '95', newString: '96', replaceAll: false }, { kind: 'replaceIfVersion', version });
  await ctx.fs.writeText(table, '姓名,分数\n小红,88\n', { kind: 'replaceIfVersion', version: next.version });
  assert.equal(await text('excel.csv'), '\uFEFF姓名,分数\n小红,88\n');

  // A file without the mark gets none, nor does a new one.
  await writeFile(join(cwd, 'plain.csv'), '小明,90\n');
  await ctx.fs.editText(await at('plain.csv'), change);
  assert.equal(await text('plain.csv'), '小明,95\n');
  await ctx.fs.writeText(await at('new.csv'), '小明,90\n');
  assert.equal(await text('new.csv'), '小明,90\n');
});
