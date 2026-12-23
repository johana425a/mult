/** Every stored conversation in the folder that its own header names (ADR 0108).
 *
 * The session store keeps a conversation in <working directory>/<id>, both
 * written as folder names. When the app's data moves to another place, the
 * working directory in the header follows and the folder's name does not. One
 * such conversation kept the store, and with it the whole Host, from starting.
 *
 * So the folders are put in order before the store opens them. What the store
 * would still refuse to start with is set aside beside them. Nothing is deleted. */
import { mkdir, open, readdir, realpath, rmdir, stat } from 'node:fs/promises';
import { basename, dirname, join } from 'node:path';
import { replaceFile } from './state_files.mjs';

const LOG = /^session(?:\.v([1-9][0-9]*))?\.jsonl$/;
const PACKED = /^session(?:\.v[1-9][0-9]*)?\.jsonl\.zstd$/;
const FLAT = /\.jsonl(?:\.zstd)?$/;
const RETIRED = ['sandboxMode', 'approvalPolicy'];
const AT_ONCE = 16;
const LONGEST_HEADER = 1024 * 1024;

// The store's own rule for names (session-persistence-jsonl/src/format.ts). It
// does not export it; test/session_folders.test.mjs compares the two.
const written = text => text.split('').map(unit => /[A-Za-z0-9._-]/.test(unit) ? unit
  : '~' + unit.charCodeAt(0).toString(16).toUpperCase().padStart(4, '0')).join('');
export const conversationFolder = id => id === '.' || id === '..' ? id.replaceAll('.', '~002E') : written(id);
export function directoryFolder(cwd) {
  if (cwd === undefined) return '_no-cwd';
  const name = cwd.split(/[\\/:]+/).map(written).join('-').replace(/^-+/, '') || 'root';
  return `--${name.slice(0, 251)}--`;
}

// What cannot be read here is the store's to report.
const entries = folder => readdir(folder, { withFileTypes: true }).catch(() => []);
const missing = cause => cause?.code === 'ENOENT';
const orFalse = async promise => { try { return await promise; } catch (cause) { if (missing(cause)) return false; throw cause; } };
const exists = path => orFalse(stat(path).then(() => true));
/** Two spellings of one folder, such as D:\ and d:\, are the same place. */
const same = (one, other) => one === other || orFalse(Promise.all([realpath(one), realpath(other)]).then(([a, b]) => a === b));

async function headerOf(path) {
  const file = await open(path, 'r');
  try {
    const parts = [];
    for (let size = 0; size < LONGEST_HEADER;) {
      const { bytesRead, buffer } = await file.read(Buffer.alloc(8192), 0, 8192, null);
      if (!bytesRead) return null;
      const end = buffer.subarray(0, bytesRead).indexOf(10);
      parts.push(buffer.subarray(0, end < 0 ? bytesRead : end)); size += bytesRead;
      if (end >= 0) return JSON.parse(Buffer.concat(parts).toString('utf8'));
    }
    return null;
  } finally { await file.close(); }
}

/** One folder as the store would see it, or `null` where the store passes over it. */
async function recordIn(folder, root) {
  const names = (await entries(folder)).map(entry => entry.name);
  if (names.some(name => PACKED.test(name))) return { folder, refused: 'packed' };
  const [log] = names.filter(name => LOG.test(name)).map(name => ({ name, version: Number(LOG.exec(name)[1] ?? 0) }))
    .sort((one, other) => other.version - one.version);
  const header = log && await headerOf(join(folder, log.name)).catch(() => null);
  if (!header || typeof header !== 'object') return null;
  if (RETIRED.some(name => Object.hasOwn(header, name))) return { folder, refused: 'retired_header' };
  const { id, cwd, version } = header;
  if (typeof id !== 'string' || cwd === '' || !['string', 'undefined'].includes(typeof cwd)) return null;
  if (!id) return { folder, refused: 'no_id' };
  if (Number.isSafeInteger(version) && version !== log.version) return { folder, refused: 'other_version' };
  return { folder, id, log: join(folder, log.name), place: join(root, directoryFolder(cwd), conversationFolder(id)) };
}

/** Put the conversations under `root` where the store looks for them. */
export async function putConversationsInPlace(root, { warn = console.warn } = {}) {
  const moved = [], aside = [], failed = [], emptied = new Set();
  const asideRoot = join(dirname(root), 'sessions-set-aside');
  async function setAside(path, reason) {
    const place = join(asideRoot, basename(dirname(path)), basename(path));
    let free = place;
    for (let copy = 2; await exists(free); copy++) free = `${place}-${copy}`;
    await mkdir(dirname(free), { recursive: true });
    await replaceFile(path, free);
    aside.push({ from: path, to: free, reason }); emptied.add(dirname(path));
  }
  // One that cannot be moved must not keep the others from their place.
  const attempt = async step => { try { await step(); } catch (cause) { failed.push(cause); } };

  const folders = [];
  for (const project of (await entries(root)).filter(entry => entry.isDirectory())) {
    for (const entry of await entries(join(root, project.name))) {
      const path = join(root, project.name, entry.name);
      if (entry.isDirectory()) folders.push(path);
      else if (entry.isFile() && FLAT.test(entry.name)) await attempt(() => setAside(path, 'old_layout'));
    }
  }
  const conversations = new Map();
  for (let at = 0; at < folders.length; at += AT_ONCE) {
    const records = await Promise.all(folders.slice(at, at + AT_ONCE).map(folder => recordIn(folder, root)));
    for (const record of records.filter(Boolean)) {
      if (record.refused) await attempt(() => setAside(record.folder, record.refused));
      else conversations.set(record.id, [...conversations.get(record.id) ?? [], record]);
    }
  }
  for (const copies of conversations.values()) await attempt(async () => {
    if (copies.length > 1) {
      // The one written last is the one that was in use.
      for (const copy of copies) copy.written = (await stat(copy.log)).mtimeMs;
      copies.sort((one, other) => other.written - one.written);
      for (const copy of copies.slice(1)) await setAside(copy.folder, 'second_copy');
    }
    const [{ folder, place }] = copies;
    if (await same(folder, place)) return;
    if (await exists(place)) await setAside(place, 'in_the_way');
    await mkdir(dirname(place), { recursive: true, mode: 0o700 });
    await replaceFile(folder, place);
    moved.push({ from: folder, to: place }); emptied.add(dirname(folder));
  });
  for (const project of emptied) await rmdir(project).catch(() => {}); // only an empty folder goes

  const reasons = list => [...new Set(list)].join(', ');
  if (moved.length) warn(`Harness: ${moved.length} stored conversation(s) lay under the name of an earlier folder and were put in place.`);
  if (aside.length) warn(`Harness: ${aside.length} stored record(s) the session store refuses were set aside in ${basename(asideRoot)} (${reasons(aside.map(item => item.reason))}).`);
  if (failed.length) warn(`Harness: ${failed.length} stored conversation(s) could not be put in place (${reasons(failed.map(cause => cause.code ?? cause.message))}).`);
  return { moved, aside, failed };
}
