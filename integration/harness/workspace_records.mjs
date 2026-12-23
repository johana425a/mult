/** The library's records of workspaces and reminders, in a state it starts with (ADR 0025).
 *
 * The library checks `storage/workspace.json` when it opens and refuses to
 * start over the smallest contradiction: two records of one folder, a record
 * outside the order, a file that is no JSON. Then no conversation could be
 * answered any more, and nothing in the app could change that.
 *
 * So the file is checked before the library opens it. A contradiction is
 * resolved; what the library needs to know about the sessions it reads again
 * from the sessions themselves (`initialized: false`). The names and numbers of
 * the workspaces are also in `workspace-folders.json`, for a file that is lost. */
import { copyFile, mkdir } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import { join } from 'node:path';
import { damagedName, readStateFile, readText, writeStateFile } from './state_files.mjs';

const VERSION = 2; // of the library's domain `workspace`
const isObject = value => Boolean(value) && typeof value === 'object' && !Array.isArray(value);
const texts = value => Array.isArray(value) ? value.filter(item => typeof item === 'string') : [];
const isRecord = row => isObject(row) && ['path', 'title', 'createdAt', 'updatedAt'].every(key => typeof row[key] === 'string')
  && Array.isArray(row.sessionIds) && row.sessionIds.every(id => typeof id === 'string');
const isState = state => isObject(state) && typeof state.initialized === 'boolean' && Array.isArray(state.workspaceIds)
  && ['workspaceIds', 'archivedSessionIds', 'pinnedSessionIds'].every(key => texts(state[key]).length === (state[key]?.length ?? 0));

/** Whether the library would start with this document. */
function accepted({ global: state, tables }) {
  if (state == null) return true; // never written: the library reads all sessions
  if (!isState(state) || !isObject(tables)) return false;
  const rows = { ...tables.workspaces }, order = state.workspaceIds, pending = state.pendingMutation?.workspaceId;
  if (order.includes(pending)) return false;
  delete rows[pending]; // the library ends this change itself
  const held = Object.values(rows);
  if (!held.every(isRecord) || new Set(order).size !== order.length || !order.every(id => Object.hasOwn(rows, id))
    || state.initialized && order.length !== held.length) return false;
  const sessions = held.flatMap(row => row.sessionIds);
  return new Set(held.map(row => row.path)).size === held.length && new Set(sessions).size === sessions.length;
}

function resolved(document, known) {
  const state = isObject(document?.global) ? document.global : {}, stored = isObject(document?.tables?.workspaces) ? document.tables.workspaces : {};
  const now = new Date().toISOString(), text = (value, other) => typeof value === 'string' ? value : other;
  const order = texts(state.workspaceIds), place = id => order.includes(id) ? order.indexOf(id) : order.length;
  const rows = [...Object.entries(stored), ...known.map(({ id, ...row }) => [id, row])]
    .filter(([id, row]) => typeof id === 'string' && id && isObject(row) && typeof row.path === 'string' && row.path)
    .map(([id, row]) => [id, { path: row.path, title: text(row.title, row.path), sessionIds: texts(row.sessionIds),
      createdAt: text(row.createdAt, now), updatedAt: text(row.updatedAt, now) }]);
  // A session in two records belongs where its own header says, which the library looks up.
  const holders = new Map();
  for (const [, row] of rows) for (const id of row.sessionIds) holders.set(id, (holders.get(id) ?? 0) + 1);
  // Of two records of one folder stays the one with the conversations.
  const workspaces = new Map(), paths = new Map();
  for (const [id, row] of rows.toSorted((one, other) => other[1].sessionIds.length - one[1].sessionIds.length || place(one[0]) - place(other[0]))) {
    const own = row.sessionIds.filter(session => holders.get(session) === 1);
    if (paths.has(row.path)) paths.get(row.path).sessionIds.push(...own);
    else if (!workspaces.has(id)) { const kept = { ...row, sessionIds: own }; workspaces.set(id, kept); paths.set(row.path, kept); }
  }
  const archivedSessionIds = [...new Set(texts(state.archivedSessionIds))];
  return { unit: { name: 'workspace', version: VERSION }, tables: { workspaces: Object.fromEntries(workspaces) }, global: {
    initialized: false, ...typeof state.defaultWorkspaceId === 'string' && { defaultWorkspaceId: state.defaultWorkspaceId },
    workspaceIds: [...workspaces.keys()].sort((one, other) => place(one) - place(other)), archivedSessionIds,
    pinnedSessionIds: [...new Set(texts(state.pinnedSessionIds))].filter(id => !archivedSessionIds.includes(id)) } };
}

export const foldersFile = profile => join(profile, 'workspace-folders.json');

/** `workspaces` are the library's entities. */
export async function saveFolders(profile, workspaces) {
  await mkdir(profile, { recursive: true });
  await writeStateFile(foldersFile(profile), JSON.stringify({ schema: 1, folders: workspaces.map(item => item.path),
    workspaces: workspaces.map(({ id, path, title, createdAt }) => ({ id, path, title, createdAt })) }), { mode: 0o600 });
}

/** Call it before the library opens its storage. */
export async function putWorkspaceRecordsInOrder(profile, { warn = console.warn } = {}) {
  const file = join(profile, 'storage', 'workspace.json');
  // Reminders that cannot be read are lost; the conversations are not.
  await readStateFile(join(profile, 'storage', 'schedule.json'));
  const text = await readText(file);
  let document = null;
  try { document = JSON.parse(text); } catch { /* resolved below */ }
  const known = async () => (await readStateFile(foldersFile(profile)))?.workspaces ?? [];
  if (text === null) {
    const workspaces = await known();
    if (!workspaces.length) return false; // a new profile
    document = resolved(null, workspaces);
  } else {
    // A file of another version is not damaged. What to do with it is the library's decision.
    if (isObject(document) && document.unit?.name === 'workspace' && (document.unit.version !== VERSION || accepted(document))) return false;
    await copyFile(file, damagedName(file));
    document = resolved(document, await known());
  }
  await mkdir(join(profile, 'storage'), { recursive: true });
  await writeStateFile(file, JSON.stringify(document, null, 2) + '\n', { mode: 0o600 });
  warn(`Harness: the list of workspaces could not be used as it was and was put in order (${document.global.workspaceIds.length} workspace(s)).`);
  return true;
}
