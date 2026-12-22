"""The packager drops only files nothing loads, and leaves no empty folders (ADR 0027)."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'installer'))
import unused_payload
sys.path.insert(0, str(ROOT / 'scripts'))
import offline_tokenizer

SITE = 'runtime/python/Lib/site-packages/'
MEDIA = 'runtime/openmaic-standalone/.next/static/media/'

UNUSED = (
    SITE + 'deeptutor_web/server.js',
    SITE + 'deeptutor_web/public/logo.png',
    SITE + 'litellm/proxy/_experimental/out/index.html',
    SITE + 'pymupdf/mupdf-devel/include/mupdf/fitz.h',
    SITE + 'pythonwin/pywin/idle/idle.py',
    SITE + 'PyWin32.chm',
    SITE + 'cv2/opencv_videoio_ffmpeg500_64.dll',
    SITE + 'botocore/data/ec2/2016-11-15/service-2.json.gz',
    SITE + 'litellm/litellm_core_utils/tokenizers/9b5ad71b2ce5302211f9c61530b329a4922fc6a4',
    'runtime/render-service/node_modules/hyperframes-resource-producer/dist/index.js',
    'runtime/render-service/node_modules/echarts/index.js',
    'runtime/render-service/node_modules/@shikijs/langs/dist/python.mjs',
    'runtime/harness/node_modules/node-pty/prebuilds/win32-arm64/conpty.node',
    'runtime/harness/node_modules/node-pty/prebuilds/win32-x64/conpty.pdb',
    'runtime/harness/node_modules/@types/node/fs.d.ts',
    'runtime/harness/node_modules/zod/index.d.mts',
    'runtime/render-service/node_modules/@hyperframes/producer/dist/index.js.map',
    'runtime/openmaic-standalone/lib/server/agent-runtime/runner.ts',
    'runtime/openmaic-standalone/components/header.tsx',
    'runtime/desktop/locales/sw.pak',
    'runtime/chromium/chrome-win64/locales/ta_FEMININE.pak',
    MEDIA + 'inter-latin-700-normal.0abc.woff',
    'runtime/render-service/node_modules/@fontsource/inter/files/inter-latin-400-normal.woff',
)
USED = (
    SITE + 'deeptutor/__init__.py',
    SITE + 'litellm/proxy/_experimental/mcp_server/server.py',
    SITE + 'litellm/main.py',
    SITE + 'litellm/litellm_core_utils/tokenizers/anthropic_tokenizer.json',
    SITE + 'cv2/cv2.pyd',
    SITE + 'win32/win32api.pyd',
    SITE + 'botocore/data/endpoints.json',
    SITE + 'botocore/data/bedrock-runtime/2023-09-30/service-2.json.gz',
    SITE + 'botocore/data/sts/2011-06-15/service-2.json.gz',
    'runtime/render-service/node_modules/@hyperframes/producer/dist/index.js',
    'runtime/render-service/node_modules/@openmaic/renderer/package.json',
    'runtime/render-service/node_modules/katex/dist/katex.min.css',
    'runtime/render-service/preview-slide-client.js',
    'runtime/render-service/src/resource-settings.d.mts',
    'runtime/harness/node_modules/node-pty/prebuilds/win32-x64/conpty.node',
    'runtime/harness/node_modules/@types/node/package.json',
    'runtime/openmaic-standalone/lib/server/agent-runtime/import-pptx-worker.mjs',
    'runtime/openmaic-standalone/lib/prompts/templates/outline/system.md',
    'runtime/openmaic-standalone/public/captions/example.ts',
    'runtime/openmaic-standalone/packages/@openmaic/generation/dist/index.js',
    'runtime/desktop/locales/en-US.pak',
    'runtime/desktop/resources.pak',
    'runtime/chromium/chrome-win64/locales/de_FEMININE.pak',
    MEDIA + 'inter-latin-700-normal.0def.woff2',
    MEDIA + 'only-old-format.0abc.woff',
    'runtime/render-service/node_modules/@fontsource/inter/files/inter-latin-400-normal.woff2',
    'integration/harness/host.mjs',
)
# Chromium's file names for each display language of ADR 0019.
CHROMIUM_LOCALES = {'en': 'en-US', 'zh': 'zh-CN', 'pt': 'pt-BR'}


class UnusedPayloadTests(unittest.TestCase):
    def test_every_dropped_tokenizer_table_has_a_verified_copy_that_litellm_uses(self):
        dropped = {name.rpartition('/')[2] for name in unused_payload.UNUSED_FILES if '/tokenizers/' in name}
        self.assertEqual(len(dropped), 3)
        self.assertLessEqual(dropped, {offline_tokenizer.cache_key(url) for _, url, _ in offline_tokenizer.TABLES})
        import tiktoken.load
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ), \
                patch.object(tiktoken.load, 'read_file_cached', tiktoken.load.read_file_cached):
            cache = offline_tokenizer.configure_tokenizer_cache(Path(folder), repair=False)
            code = ('import os, tiktoken; tiktoken.get_encoding = lambda name: None; '
                    'import litellm.litellm_core_utils.default_encoding; print(os.environ["TIKTOKEN_CACHE_DIR"])')
            used = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, timeout=120)
        self.assertEqual(used.stdout.strip(), str(cache), used.stderr[-800:])

    def stage(self, root, names):
        for name in names:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'12345')

    def test_prune_removes_exactly_the_unused_files(self):
        with tempfile.TemporaryDirectory(prefix='DS unused fixture ') as directory:
            root = Path(directory)
            self.stage(root, UNUSED + USED)
            report = unused_payload.prune(root)
            left = {path.relative_to(root).as_posix() for path in root.rglob('*') if path.is_file()}
            self.assertEqual(left, set(USED))
            self.assertEqual(sum(row['files'] for row in report.values()), len(UNUSED))
            self.assertEqual(sum(row['bytes'] for row in report.values()), 5 * len(UNUSED))
            # An installed junction must not point at a folder the archive cannot carry.
            self.assertEqual([p for p in root.rglob('*') if p.is_dir() and not any(p.iterdir())], [])
            self.assertEqual(unused_payload.prune(root), {})

    def test_every_display_language_keeps_its_browser_files(self):
        languages = json.loads((ROOT / 'desktop/startup-locales.json').read_text('utf-8'))
        for language in languages:
            self.assertIn(CHROMIUM_LOCALES.get(language, language), unused_payload.LOCALES_KEPT)

    def test_application_source_is_never_selected(self):
        import release_runtime_binding
        names = release_runtime_binding.source_names(ROOT)
        mapped = {row['runtime'] for row in release_runtime_binding.direct_map(names)}
        self.assertTrue(mapped)
        self.assertEqual(unused_payload.select(mapped), {})

    def test_required_terminal_assets_are_kept(self):
        manifest = json.loads((ROOT / 'integration/harness/dependency-manifest.json').read_text('utf-8'))
        assets = ['runtime/harness/' + row['path'] for row in manifest['windows_runtime_assets']]
        self.assertTrue(assets)
        self.assertEqual(unused_payload.select(assets), {})


if __name__ == '__main__':
    unittest.main()
