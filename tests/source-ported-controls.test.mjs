// Behaviour that used to exist only as text patches on compiled bundles now
// lives in the web source. These checks run without the web dependencies:
// the desktop controls are plain JS, and the pure TypeScript rules are loaded
// with Node's type stripping (node --test tests/source-ported-controls.test.mjs).
import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const web = path.join(root, 'upstream/DeepTutor/web');
const read = file => readFileSync(file, 'utf8');

/** The integration code inside a generated web module (see scripts/sync_desktop_controls.py). */
function bodyOf(text) {
  const lines = text.split('\n');
  while (lines.length && lines[0].startsWith('// ')) lines.shift();
  const joined = lines.join('\n').trimEnd();
  const trailer = joined.lastIndexOf('\nexport {');
  return (trailer >= 0 ? joined.slice(0, trailer) : joined).trim();
}

/** Import pure TypeScript modules in a child Node with type stripping and return JSON. */
function runTs(modules, body) {
  const imports = Object.entries(modules)
    .map(([name, file]) => `const ${name} = await import(${JSON.stringify(pathToFileURL(path.join(web, file)).href)});`)
    .join('\n');
  const code = `${imports}\nconst result = await (async () => { ${body} })();\nprocess.stdout.write(JSON.stringify(result));`;
  const output = execFileSync(process.execPath,
    ['--experimental-strip-types', '--no-warnings', '--input-type=module', '-e', code], { encoding: 'utf8' });
  return JSON.parse(output);
}

const modules = {
  'background_jobs.js': ['background-jobs.js', ['createBackgroundJobs', 'jobsFinishedInSession']],
  'management_controls.js': ['management-controls.js', ['createManagementControls']],
  'workspace_interactions.js': ['workspace-interactions.js', ['createWorkspaceInteractions']],
};

test('web desktop controls are the shipped integration code plus an export', () => {
  for (const [name, [target, exported]] of Object.entries(modules)) {
    const module = read(path.join(web, 'lib/desktop-controls', target));
    assert.equal(bodyOf(module), read(path.join(root, 'integration/frontend', name)).trim(), target);
    assert.match(module, new RegExp(`export \\{ ${exported.join(', ')} \\};\\n$`), target);
  }
});

test('the web copy of the job monitor reports only finished jobs of the open conversation', () => {
  const source = bodyOf(read(path.join(web, 'lib/desktop-controls/background-jobs.js')));
  const { jobsFinishedInSession } = Function(source + '\nreturn {jobsFinishedInSession};')();
  const job = (id, session_id, status) => ({ id, session_id, status });
  const before = new Map([['a', true], ['b', true], ['c', false], ['d', true]]);
  const list = [job('a', 's1', 'completed'), job('b', 's2', 'failed'), job('c', 's1', 'completed'),
    job('d', 's1', 'killed'), job('e', 's1', 'completed')];
  assert.deepEqual(jobsFinishedInSession(before, list, 's1').map(item => item.id), ['a']);
  assert.deepEqual(jobsFinishedInSession(null, list, 's1'), []);
  assert.deepEqual(jobsFinishedInSession(before, list, ''), []);
});

test('the source wires the shared controls into the chat composer and the workspace page', () => {
  const access = read(path.join(web, 'components/education/AccessLevelControl.tsx'));
  assert.match(access, /createManagementControls\(React, AccessLevelSelector, BackgroundJobs, standaloneCopy\)/);
  assert.match(access, /export function AccessLevelControl\(props: ManagementControlsProps\)/);
  const composer = read(path.join(web, 'components/chat/home/ChatComposer.tsx'));
  assert.match(composer, /<AccessLevelControl compact /);
  const page = read(path.join(web, 'components/education/HarnessWorkspaceAgent.tsx'));
  assert.match(page, /<WorkspaceInteractions key=\{session\.id\} sessionId=\{session\.id\}/);
  assert.match(page, /onChange=\{setAccessLevel\} onSaving=\{setAccessSaving\} sessionId=\{session\?\.id\}/);
  assert.match(page, /api\.turn\(sessionId, text, modelSelection, level\)/);
  assert.match(page, /api\.cancel\(session\.id, session\.run_id\)/);
});

test('workspace agent composer rules', () => {
  const result = runTs({ tasks: 'lib/workspace-agent-tasks.ts' }, `
    const { MAX_WORKSPACE_TASK_CHARS: max, workspaceDraftKey, selectableWorkspace, migratedLocation, workspaceTaskProblem } = tasks;
    const moved = { id: 'old', archived: true, read_only: true, migrated_workspace_id: 'native-x' };
    const list = [moved, { id: 'gone', archived: true, native_workspace_id: 'native-x' },
      { id: 'new', native_workspace_id: 'native-x' }];
    return {
      max,
      keys: [workspaceDraftKey('w1', 's1'), workspaceDraftKey('w1', 's2'), workspaceDraftKey('w2', 's1'), workspaceDraftKey('w1', null), workspaceDraftKey('', null)],
      selectable: [selectableWorkspace({ id: 'a' }), selectableWorkspace({ id: 'b', archived: true }), selectableWorkspace(moved)],
      next: migratedLocation(moved, list)?.id ?? null,
      none: migratedLocation({ id: 'x' }, list) ?? null,
      problems: [
        workspaceTaskProblem({ accessSaving: false, accessLevel: 'workspace', text: 'a'.repeat(max) }),
        workspaceTaskProblem({ accessSaving: false, accessLevel: 'full', text: 'a'.repeat(max + 1) }),
        workspaceTaskProblem({ accessSaving: false, accessLevel: null, text: 'short' }),
        workspaceTaskProblem({ accessSaving: true, accessLevel: 'full', text: 'short' }),
        workspaceTaskProblem({ accessSaving: false, accessLevel: 'admin', text: 'short' }),
      ],
    };`);
  assert.equal(result.max, 24000);
  assert.equal(new Set(result.keys.slice(0, 4)).size, 4, 'each session, and a workspace without one, keeps its own draft');
  assert.equal(result.keys[4], null);
  assert.deepEqual(result.selectable, [true, false, true]);
  assert.equal(result.next, 'new');
  assert.equal(result.none, null);
  assert.deepEqual(result.problems, [null, 'length', 'access', 'access', 'access']);
});

test('reading refresh never steps back and never overwrites annotation edits', () => {
  const result = runTs({ refresh: 'lib/reading-refresh.ts' }, `
    const { acceptsRefreshedMaterial: ok, annotationSnapshot, mayReplaceAnnotations } = refresh;
    const writes = { version: 3, pending: 0 };
    const snapshot = annotationSnapshot(writes);
    const quiet = mayReplaceAnnotations(snapshot, writes);
    writes.version++;
    const edited = mayReplaceAnnotations(snapshot, writes);
    const pending = annotationSnapshot({ version: 1, pending: 1 });
    return {
      accepted: [ok({ material_id: 'm', revision: 2 }, 'm', 2), ok({ material_id: 'm', revision: 3 }, 'm', 2),
        ok({ material_id: 'm', revision: 1 }, 'm', undefined)],
      rejected: [ok({ material_id: 'm', revision: 1 }, 'm', 2), ok({ material_id: 'x', revision: 9 }, 'm', 1),
        ok({ material_id: 'm' }, 'm', 1), ok({ material_id: 'm', revision: 1.5 }, 'm', 1), ok(null, 'm', 1)],
      quiet, edited, pending, pendingAllowed: mayReplaceAnnotations(pending, { version: 1, pending: 0 }),
    };`);
  assert.deepEqual(result.accepted, [true, true, true]);
  assert.deepEqual(result.rejected, [false, false, false, false, false]);
  assert.equal(result.quiet, true);
  assert.equal(result.edited, false);
  assert.equal(result.pending, null);
  assert.equal(result.pendingAllowed, false);
});

test('dates follow the interface language and fall back safely', () => {
  const result = runTs({ datetime: 'lib/datetime.ts' }, `
    const server = datetime.interfaceLocale();
    const locale = lang => { globalThis.document = { documentElement: { lang } }; return datetime.interfaceLocale(); };
    const values = [locale('zh-CN'), locale('zh'), locale('en'), locale(''), locale('not a tag!')];
    delete globalThis.document;
    return { server, values, getLocale: datetime.getLocale('zh') };`);
  assert.equal(result.server, 'en-US');
  assert.deepEqual(result.values, ['zh-CN', 'zh', 'en', 'en-US', 'en-US']);
  assert.equal(result.getLocale, 'en-US');
});
