"""Third-party files that DeepSteam ships but never loads (ADR 0027).

The packaging job calls `prune` on the staged runtime before it writes the build
receipts, so the receipts, the payload manifest and the installed copy all describe
the same reduced file set. Every rule names one exact location or file type; there is
no size or name heuristic, and the licences of everything that still ships stay in place.
"""
from __future__ import annotations

import os
from pathlib import Path
import re

SITE_PACKAGES = 'runtime/python/Lib/site-packages/'
RENDERER_MODULES = 'runtime/render-service/node_modules/'

# Whole folders. Each value says why nothing in DeepSteam reaches the folder.
UNUSED_FOLDERS = {
    SITE_PACKAGES + 'deeptutor_web/': 'stock DeepTutor screens; DeepSteam serves runtime/native-frontends',
    SITE_PACKAGES + 'litellm/proxy/_experimental/out/': 'admin pages of the LiteLLM proxy server, which is never started',
    SITE_PACKAGES + 'pymupdf/mupdf-devel/': 'C headers for compiling against MuPDF',
    SITE_PACKAGES + 'pythonwin/': 'the Pythonwin editor',
    RENDERER_MODULES + 'hyperframes-resource-producer/':
        'second video renderer, only for the Linux resource service (src/resource-main.ts)',
    'runtime/harness/node_modules/node-pty/prebuilds/win32-arm64/': 'terminal library for ARM64; the installer is x64 only',
    # render-service/scripts/build-slide-client.ts turns these into runtime/render-service/preview-slide-client.js.
    **{RENDERER_MODULES + name + '/': 'packages already built into preview-slide-client.js'
       for name in ('@shikijs', 'echarts', 'framer-motion', 'lucide-react', 'motion', 'motion-dom',
                    'motion-utils', 'shiki', 'zrender')},
}
UNUSED_FILES = {
    SITE_PACKAGES + 'PyWin32.chm': 'pywin32 help file',
    SITE_PACKAGES + 'cv2/opencv_videoio_ffmpeg500_64.dll': 'OpenCV video files; only still images are read (OCR)',
    # The Windows wheel of LiteLLM damages these copies (CRLF), so tiktoken would replace them.
    **{SITE_PACKAGES + 'litellm/litellm_core_utils/tokenizers/' + name:
       'tokenizer tables; runtime/tiktoken-cache holds the verified ones (scripts/offline_tokenizer.py)'
       for name in ('9b5ad71b2ce5302211f9c61530b329a4922fc6a4', 'ec7223a39ce59f226a68acc30dc1af2788490e15',
                    'fb374d419588a4632f3f557e76b4b70aebbca790')},
}

# botocore describes every AWS service. LiteLLM can only reach Bedrock and the sign-in services.
BOTOCORE_DATA = SITE_PACKAGES + 'botocore/data/'
BOTOCORE_KEPT = re.compile(r'(?:bedrock(?:-[a-z-]+)?|sts|sso|sso-oidc|signin)$')

# Chromium falls back to en-US when a language file is absent. Kept: the 12 display
# languages of ADR 0019, with every regional file Chromium has for them.
LOCALE_FOLDERS = ('runtime/desktop/locales/', 'runtime/chromium/chrome-win64/locales/')
LOCALES_KEPT = frozenset({'en-US', 'en-GB', 'zh-CN', 'zh-TW', 'ja', 'ko', 'de', 'fr', 'es', 'es-419',
                          'pt-BR', 'pt-PT', 'ru', 'vi', 'ar'})

# The classroom server runs its compiled .next folder. What it reads beside that is Markdown,
# JSON, JavaScript and public/, never the TypeScript it was compiled from.
CLASSROOM_SOURCE = re.compile(r'runtime/openmaic-standalone/(?!public/).+\.tsx?$')
DEVELOPMENT_FILE = re.compile(r'(?:\.d\.[cm]?ts|\.map|\.pdb)$')


def unused_reason(name: str) -> str | None:
    """Why this payload path is not needed at run time; None keeps the file."""
    for folder, reason in UNUSED_FOLDERS.items():
        if name.startswith(folder):
            return reason
    if name in UNUSED_FILES:
        return UNUSED_FILES[name]
    if name.startswith(BOTOCORE_DATA):
        service, separator, _ = name.removeprefix(BOTOCORE_DATA).partition('/')
        if separator and not BOTOCORE_KEPT.match(service):
            return 'AWS service descriptions other than Bedrock and sign-in'
    for folder in LOCALE_FOLDERS:
        if name.startswith(folder) and name.endswith('.pak'):
            # Chrome also has gendered variants such as de_FEMININE.pak.
            if name.removeprefix(folder).removesuffix('.pak').partition('_')[0] not in LOCALES_KEPT:
                return 'browser languages the app does not offer'
    if name.startswith('runtime/') and '/node_modules/' in name and DEVELOPMENT_FILE.search(name):
        return 'type declarations, source maps and debug symbols'
    if '/node_modules/' not in name and CLASSROOM_SOURCE.match(name):
        return 'TypeScript sources of the compiled classroom'
    return None


def _woff_twin(name: str) -> str | None:
    """Key shared by the .woff and .woff2 copies of one font, or None for other files.

    Compiled screens insert a content hash (`inter-700.<hash>.woff`), so the part before
    the first dot identifies the font there. Packages keep the plain file name.
    """
    folder, _, base = name.rpartition('/')
    if not name.startswith('runtime/') or not base.endswith(('.woff', '.woff2')):
        return None
    if folder.endswith('/static/media'):
        return folder + '/' + base.split('.', 1)[0]
    return folder + '/' + base.rsplit('.', 1)[0] if '/node_modules/' in name else None


def select(names) -> dict[str, str]:
    """Map every unused path to its reason."""
    names = list(names)
    modern = {_woff_twin(name) for name in names if name.endswith('.woff2')} - {None}
    chosen = {}
    for name in names:
        reason = unused_reason(name)
        if reason is None and name.endswith('.woff') and _woff_twin(name) in modern:
            reason = 'old font format; the bundled browsers load the .woff2 copy'
        if reason:
            chosen[name] = reason
    return chosen


def _native(path: Path) -> str:
    value = str(Path(path).absolute())
    return value if os.name != 'nt' or value.startswith('\\\\?\\') else '\\\\?\\' + value


def prune(stage: Path) -> dict[str, dict[str, int]]:
    """Delete the unused files of a staged runtime, then folders left empty by that.

    Run it before links are created: a link whose target disappeared must stop the build.
    """
    root = _native(stage)
    names = []
    for directory, folders, files in os.walk(os.path.join(root, 'runtime')):
        folders[:] = [name for name in folders if not os.path.islink(os.path.join(directory, name))]
        names += [os.path.relpath(os.path.join(directory, name), root).replace(os.sep, '/') for name in files]
    report: dict[str, dict[str, int]] = {}
    emptied = set()
    for name, reason in select(names).items():
        path = os.path.join(root, *name.split('/'))
        row = report.setdefault(reason, {'files': 0, 'bytes': 0})
        row['files'] += 1
        row['bytes'] += os.stat(path).st_size
        os.remove(path)
        emptied.add(os.path.dirname(path))
    for folder in sorted(emptied, key=len, reverse=True):
        # A folder may already be gone: the walk up from a deeper one removed it.
        while folder != root and os.path.isdir(folder) and not os.listdir(folder):
            os.rmdir(folder)
            folder = os.path.dirname(folder)
    return report
