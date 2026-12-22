"""The build stops when an installed service would not find a package it loads (ADR 0028)."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
CHECK = ROOT / '.github/ci/runtime_modules.mjs'
WORKER = 'runtime/openmaic-standalone/lib/server/agent-runtime/import-pptx-worker.mjs'
DATABASE = '''exports.PGlite = class { async query() { return {rows: [{answer: 1}]}; } async close() {} };'''


@unittest.skipUnless(shutil.which('node'), 'Node.js is required')
class RuntimeModules(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.stage = Path(folder.name).resolve()
        self.put('runtime/harness/sidecar.mjs', "import { host } from './host.mjs';\nimport 'node:path';")
        self.put('runtime/harness/host.mjs', "import {\n  one,\n} from '@scope/one/part';\nconst two = await import('two');")
        self.put('runtime/render-service/src/main.ts', "import type { Gone } from 'types-only';\nimport { a } from './part.js';")
        self.put('runtime/render-service/src/part.ts', "// import 'only-a-comment';\nexport { b } from 'three';")
        self.put('runtime/render-service/src/chunk-worker.ts', "import fs from 'fs';")
        self.put('runtime/render-service/preview-slide-client.js', '')
        self.put(WORKER, "import { parseHTML } from 'linkedom/worker';")
        self.put('runtime/pglite/package.json', '{}')
        for name in ('runtime/harness/node_modules/@scope/one', 'runtime/harness/node_modules/two',
                     'runtime/render-service/node_modules/three', 'runtime/openmaic-standalone/node_modules/linkedom',
                     'runtime/pglite/node_modules/@electric-sql/pglite'):
            self.put(name + '/package.json', json.dumps({'main': 'index.js'}))
            self.put(name + '/index.js', DATABASE if name.endswith('pglite') else '')

    def put(self, name, text):
        path = self.stage / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, 'utf-8')

    def check(self):
        return subprocess.run([shutil.which('node'), str(CHECK), str(self.stage)],
                              capture_output=True, text=True, encoding='utf-8', timeout=60)

    def test_complete_stage_passes(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_each_missing_package_is_named_with_the_file_that_needs_it(self):
        for package in ('runtime/harness/node_modules/@scope/one', 'runtime/render-service/node_modules/three',
                        'runtime/openmaic-standalone/node_modules/linkedom',
                        'runtime/pglite/node_modules/@electric-sql/pglite'):
            shutil.rmtree(self.stage / package)
        (self.stage / 'runtime/render-service/preview-slide-client.js').unlink()
        result = self.check()
        self.assertEqual(result.returncode, 1)
        for name, owner in (('runtime/render-service/preview-slide-client.js', 'preview-renderer.ts'),
                            ('@scope/one', 'host.mjs'), ('three', 'part.ts'), ('linkedom', 'import-pptx-worker.mjs'),
                            ('@electric-sql/pglite', 'package.json')):
            line = next(row for row in result.stderr.splitlines() if row.startswith(f'Missing: {name},'))
            self.assertTrue(line.endswith(owner), line)
        self.assertNotIn('types-only', result.stderr)
        self.assertNotIn('only-a-comment', result.stderr)

    def test_every_pinned_runtime_dependency_is_built_and_checked(self):
        build = (ROOT / '.github/ci/windows_build.py').read_text('utf-8')
        check = CHECK.read_text('utf-8')
        for folder in (ROOT / 'runtime-dependencies').iterdir():
            self.assertIn(f"'runtime-dependencies/{folder.name}'", build)
            for package in json.loads((folder / 'package.json').read_text('utf-8'))['dependencies']:
                self.assertIn(f"['runtime/{folder.name}/package.json', '{package}']", check)

    def test_removal_rules_keep_the_classroom_database(self):
        sys.path.insert(0, str(ROOT / 'installer'))
        import unused_payload
        base = 'runtime/pglite/node_modules/@electric-sql/pglite/'
        for name in ('package.json', 'dist/index.cjs', 'dist/index.js', 'dist/pglite.wasm', 'dist/pglite.data',
                     'dist/initdb.wasm', 'dist/vector.tar.gz'):
            self.assertIsNone(unused_payload.unused_reason(base + name))


if __name__ == '__main__':
    unittest.main()
