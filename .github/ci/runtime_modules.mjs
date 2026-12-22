/** Stops the build when an installed service would not find a package it loads (ADR 0028).
 *
 *     node runtime_modules.mjs <stage>
 *
 * A bundler checks the imports of the screens and the classroom server. It never sees the code
 * below, which runs from its own files. Starting at each entry, this follows relative imports
 * and looks for every package in the staged tree the way Node does.
 */
import {existsSync, readFileSync, statSync} from 'node:fs';
import {builtinModules, createRequire} from 'node:module';
import {dirname, join, relative, resolve} from 'node:path';

const ENTRIES = [
  'runtime/harness/sidecar.mjs',
  'runtime/render-service/src/main.ts',
  'runtime/render-service/src/chunk-worker.ts',   // started from its path by chunk-executor.ts
  // Started with new Worker(path) by lib/server/agent-runtime/import-pptx.ts.
  'runtime/openmaic-standalone/lib/server/agent-runtime/import-pptx-worker.mjs',
];
// Packages the bundled classroom server loads from a path it builds at run time.
const NAMED_AT_RUN_TIME = [
  // lib/persistence/deepsteam-local-pool.ts
  ['runtime/pglite/package.json', '@electric-sql/pglite'],
];

// Files the build makes in place of packages it leaves out (installer/unused_payload.py).
const BUILT = [
  ['runtime/render-service/preview-slide-client.js', 'runtime/render-service/src/preview-renderer.ts'],
];

const stage = resolve(process.argv[2]);
const builtin = new Set(builtinModules);
const IMPORT = /(?:\brequire\(\s*|\bimport\(\s*|\b(?:import|export)\s+(?!type\b)[^'"`;()]*?\bfrom\s*|\bimport\s*)(["'])([^"'\s$`]+)\1/g;
const missing = [], seen = new Set();

function findPackage(from, name) {
  return createRequire(from).resolve.paths(name).some(folder => existsSync(join(folder, name, 'package.json')));
}

function sourceFile(from, name) {
  const base = resolve(dirname(from), name);
  // TypeScript sources import "./file.js" for file.ts.
  return [base, base.replace(/\.js$/, '.ts'), base + '.ts', base + '.js', join(base, 'index.ts')]
    .find(path => existsSync(path) && statSync(path).isFile());
}

function visit(file) {
  if (seen.has(file)) return;
  seen.add(file);
  const code = readFileSync(file, 'utf8').replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
  for (const [, , name] of code.matchAll(IMPORT)) {
    if (name.startsWith('node:') || name.endsWith('.json')) continue;
    if (name.startsWith('.')) {
      const next = sourceFile(file, name);
      if (next) visit(next);
      else missing.push([file, name]);
      continue;
    }
    const packageName = name.split('/').slice(0, name.startsWith('@') ? 2 : 1).join('/');
    if (!builtin.has(packageName) && !findPackage(file, packageName)) missing.push([file, packageName]);
  }
}

for (const entry of ENTRIES) visit(join(stage, entry));
for (const [from, name] of NAMED_AT_RUN_TIME) if (!findPackage(join(stage, from), name)) missing.push([join(stage, from), name]);
for (const [name, owner] of BUILT) if (!existsSync(join(stage, name))) missing.push([join(stage, owner), name]);
if (missing.length) {
  for (const [file, name] of missing) console.error(`Missing: ${name}, needed by ${relative(stage, file)}`);
  process.exit(1);
}

// The database must also open with the bundled Node.
const {PGlite} = createRequire(join(stage, 'runtime/pglite/package.json'))('@electric-sql/pglite');
const database = new PGlite();
const {rows} = await database.query('select 1 as answer');
await database.close();
if (rows[0]?.answer !== 1) throw new Error('The classroom database did not answer');
console.log(`Runtime packages: ${seen.size} files checked, nothing missing; the classroom database answers.`);
