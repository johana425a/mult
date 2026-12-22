/** One owner for the Host's JSON state files (ADR 0025).
 * A state file is replaced whole or not at all, a briefly locked file does not
 * fail a conversation, and a damaged file does not keep the Host from starting. */
import { open, readFile, rename, rm } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';

// Windows refuses to replace a file while an antivirus scan, a search index or
// a backup holds it open. These locks last milliseconds to a few seconds.
const LOCKED = new Set(['EPERM', 'EACCES', 'EBUSY']);
const RETRY_DELAYS_MS = [20, 40, 80, 160, 320, 500, 750, 1000];
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

/** Move a file over another one, waiting out a short lock. */
export async function replaceFile(from, to, { move = rename, delays = RETRY_DELAYS_MS } = {}) {
  for (let attempt = 0; ; attempt++) {
    try { return await move(from, to); }
    catch (cause) {
      if (!LOCKED.has(cause.code) || attempt >= delays.length) throw cause;
      await pause(delays[attempt]);
    }
  }
}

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

/** Read a JSON object. A missing file is `null`. A damaged one is kept beside
 * the original for inspection and also reads as `null`. Only use this where
 * starting empty grants nothing; permission records must fail instead. */
export async function readStateFile(path, { onDamaged } = {}) {
  let text;
  try { text = await readFile(path, 'utf8'); }
  catch (cause) { if (cause.code === 'ENOENT') return null; throw cause; }
  try {
    const value = JSON.parse(text);
    if (value && typeof value === 'object' && !Array.isArray(value)) return value;
  } catch { /* handled below: truncated or overwritten content */ }
  const kept = path + '.damaged-' + new Date().toISOString().replace(/[:.]/g, '-');
  await replaceFile(path, kept);
  console.warn('Harness state file was damaged and set aside:', kept.split(/[\\/]/).at(-1));
  onDamaged?.(kept);
  return null;
}
