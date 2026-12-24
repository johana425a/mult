/** One owner for the Host's JSON state files (ADR 0025).
 * A state file is replaced whole or not at all, a briefly locked file does not
 * fail a conversation, and a damaged file does not keep the Host from starting. */
import { copyFile, open, readFile, rename, rm } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';

// Windows refuses to replace a file while an antivirus scan, a search index or
// a backup holds it open. These locks last milliseconds to a few seconds.
const LOCKED = new Set(['EPERM', 'EACCES', 'EBUSY']);
const RETRY_DELAYS_MS = [20, 40, 80, 160, 320, 500, 750, 1000];
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
export const damagedName = path => path + '.damaged-' + new Date().toISOString().replace(/[:.]/g, '-');
function tellDamaged(kept, onDamaged) {
  console.warn('Harness state file was damaged and set aside:', kept.split(/[\\/]/).at(-1));
  onDamaged?.(kept);
}

async function whenUnlocked(action, delays = RETRY_DELAYS_MS) {
  for (let attempt = 0; ; attempt++) {
    try { return await action(); }
    catch (cause) {
      if (!LOCKED.has(cause.code) || attempt >= delays.length) throw cause;
      await pause(delays[attempt]);
    }
  }
}

/** Move a file over another one, waiting out a short lock. */
export const replaceFile = (from, to, { move = rename, delays } = {}) => whenUnlocked(() => move(from, to), delays);

/** Replace a file in one step. The previous content survives any failure. */
export async function writeStateFile(path, data, { mode, ...replace } = {}) {
  const temporary = path + '.' + randomUUID() + '.tmp';
  try {
    const file = await open(temporary, 'w', mode);
    try {
      await file.writeFile(data);
      // Without this a power cut can leave the new name with empty content.
      await file.sync();
    } finally { await file.close(); }
    await replaceFile(temporary, path, replace);
  } catch (cause) {
    await rm(temporary, { force: true }).catch(() => {});
    throw cause;
  }
}

/** The text of a file, or `null` where there is none. */
export async function readText(path, { read = readFile } = {}) {
  try { return await whenUnlocked(() => read(path, 'utf8')); }
  catch (cause) { if (cause.code === 'ENOENT') return null; throw cause; }
}

/** Read a JSON object. A missing file is `null`. A damaged one is kept beside
 * the original for inspection and also reads as `null`. Only use this where
 * starting empty grants nothing; permission records must fail instead. */
export async function readStateFile(path, { onDamaged, read } = {}) {
  const text = await readText(path, { read });
  if (text === null) return null;
  try {
    const value = JSON.parse(text);
    if (value && typeof value === 'object' && !Array.isArray(value)) return value;
  } catch { /* handled below: truncated or overwritten content */ }
  const kept = damagedName(path);
  await replaceFile(path, kept);
  tellDamaged(kept, onDamaged);
  return null;
}

/** A state file of many records of which a save changes one or two, such as one for every conversation. A save adds a line
 * `[key, value]` at the end, and the last line of a key counts. Replacing the whole file took longer with every conversation
 * a learner ever had: with 1,200 of them each question wrote 36 MB several times over. The file is written anew once the
 * replaced lines outweigh the others. `former` is the whole-file form of an earlier version, which is taken over.
 *
 * `entries` holds what is saved, as the objects given to `save`. A value of undefined removes the key. */
export async function openStateJournal(path, { former, onDamaged, room = 8 * 2 ** 20 } = {}) {
  const entries = new Map(), sizes = new Map();
  let size = 0, anew = false, most, writing = Promise.resolve();
  const put = (key, value, bytes) => {
    if (value == null) { entries.delete(key); sizes.delete(key); } else { entries.set(key, value); sizes.set(key, bytes); }
  };
  const limit = () => { most = room; for (const bytes of sizes.values()) most += 2 * bytes; };
  const lineOf = (key, value) => JSON.stringify([key, value ?? null]) + '\n';

  let content = null;
  try { content = await whenUnlocked(() => readFile(path)); }
  catch (cause) { if (cause.code !== 'ENOENT') throw cause; }
  if (content) {
    size = content.length;
    let damaged = false;
    for (let from = 0; from < size;) {
      const end = content.indexOf(10, from), to = end < 0 ? size : end;
      if (to > from) {
        let line; try { line = JSON.parse(content.toString('utf8', from, to)); } catch { /* handled below */ }
        if (Array.isArray(line) && line.length === 2 && typeof line[0] === 'string') put(line[0], line[1], to - from + 1);
        // The process ended in the middle of the last save, which nobody has been told of.
        else if (end < 0) anew = true;
        else damaged = true;
      }
      if (end < 0) anew = true;
      from = to + 1;
    }
    if (damaged) {
      const kept = damagedName(path);
      await copyFile(path, kept); tellDamaged(kept, onDamaged); anew = true;
    }
  }
  const before = former && await readStateFile(former.path, { onDamaged });
  if (before) {
    for (const [key, value] of former.entries(before)) if (!entries.has(key)) put(key, value, lineOf(key, value).length);
    anew = true;
  }
  limit();

  let written;
  function* whole() {
    let part = '';
    written = 0;
    for (const [key, value] of entries) {
      const line = lineOf(key, value), bytes = Buffer.byteLength(line);
      sizes.set(key, bytes); written += bytes; part += line;
      if (part.length > 2 ** 20) { yield part; part = ''; }
    }
    yield part;
  }
  async function writeAnew() {
    anew = true;
    await writeStateFile(path, whole(), { mode: 0o600 });
    anew = false; size = written; limit();
  }
  async function add(text) {
    // A save that broke off left half a line: do not write behind it.
    if (anew) return writeAnew();
    const file = await whenUnlocked(() => open(path, 'a', 0o600));
    anew = true;
    try { await file.writeFile(text); await file.datasync(); } finally { await file.close(); }
    anew = false; size += Buffer.byteLength(text);
    if (size > most) await writeAnew().catch(cause => { most = size + room; anew = false; console.warn('Harness state file could not be shortened:', cause.code ?? cause.name); });
  }
  const queued = job => { const result = writing.then(job); writing = result.catch(() => {}); return result; };
  // Nobody waits for this at the start, but the first save does.
  if (anew || size > most) queued(async () => { await writeAnew(); if (before) await rm(former.path, { force: true }); })
    .catch(cause => console.warn('Harness state file could not be written anew:', cause.code ?? cause.name));
  return { entries,
    async save(changed) {
      let text = '';
      for (const [key, value] of changed) { const line = lineOf(key, value); put(key, value, Buffer.byteLength(line)); text += line; }
      return queued(() => text && add(text));
    } };
}
