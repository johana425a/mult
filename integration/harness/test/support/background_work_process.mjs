/** A Host of its own process for the tests that kill it. The provider runs in
 * the test's process, so that it still knows what was sent.
 *   node background_work_process.mjs <folder> <provider> [<where to die> <chapter>] */
import { appendFile } from 'node:fs/promises';
import { join } from 'node:path';
import { createSeats } from '../../background_seats.mjs';
import { createBackgroundWork } from '../../background_work.mjs';
import { defineWork } from '../../background_runner.mjs';
import { readStateFile, writeStateFile } from '../../state_files.mjs';

const [, , directory, provider, where = '', at = ''] = process.argv;
const die = (place, chapter) => { if (place === where && String(chapter) === at) process.kill(process.pid, 'SIGKILL'); };
const seats = createSeats();
const file = join(directory, 'book.json');

async function send({ chapter }, { priority, connection, what, signal }) {
  const seat = await seats.acquire(connection, { priority, what, signal });
  die('before-send', chapter);
  try {
    const response = await fetch(provider + '/' + chapter, { signal });
    let text = '';
    for await (const part of response.body) { text += Buffer.from(part).toString(); die('receiving', chapter); }
    die('before-save', chapter);
    seat.release('answered');
    return { complete: true, text, finish: 'stop' };
  } catch (cause) { seat.release(); throw cause; }
}

const ledger = await createBackgroundWork({ directory: join(directory, 'ledger'), seats, send, tickMs: 20, crashLimit: Number(process.env.CRASHES || 3) });
defineWork(ledger, 'book', {
  steps: ({ input }) => Array.from({ length: input.chapters }, (_, n) => ({ key: 'chapter-' + (n + 1) })),
  async run({ key }, { ask, write }) {
    const chapter = Number(key.split('-')[1]);
    await appendFile(join(directory, 'runs.txt'), chapter + '\n');
    const { text } = await ask('write', { chapter }, { connection: 'cloud' });
    die('after-save', chapter);
    await write(async number => { const book = await readStateFile(file) ?? { chapters: [] }; if (!book.chapters.some(one => one.chapter === chapter)) book.chapters.push({ chapter, text }); await writeStateFile(file, JSON.stringify({ ...book, number })); });
    die('after-product', chapter);
    return text.length;
  },
  async product({ input }) { const book = await readStateFile(file); return book?.chapters.length === input.chapters ? { chapters: book.chapters.length } : null; },
});
ledger.onFinished(async work => { await appendFile(join(directory, 'ends.txt'), work.state + '\n'); process.send?.({ state: work.state }); });
const chapters = Number(process.env.CHAPTERS || 3);
const work = await ledger.request({ workspace: 'home', key: 'book', kind: 'book', input: { chapters }, targets: ['book:1'], wanted_by: 'shelf' });
process.send?.({ state: work.state, id: work.id });
process.on('message', async message => { if (message === 'close') { await ledger.close(); process.exit(0); } });
setInterval(() => {}, 1000);
