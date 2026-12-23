"""Build a DeepSteam Windows installer candidate from a clean checkout (CI only).

Every binary input is pinned: the files listed in installer/python-runtime-manifest.json,
installer/vendor-runtime-manifest.json and installer/build_desktop_runtime.py carry their
own SHA-256; the document/OCR wheels and tzdata are resolved by exact version on PyPI and
checked against the digest PyPI publishes; npm/pnpm trees come from the repository lock
files. Nothing is committed back; outputs go to folders outside the checkout or to paths
the checkout already ignores.

Subcommands (run on windows-latest, see .github/workflows/windows-installer.yml):
  node         --cache C --dest D                 pinned Node.js for builds
  python       --cache C --stage S                portable Python runtime + tokenizer tables
  web          --stage S --node N --out O          DeepTutor native frontend (Next standalone)
  classroom    --stage S --node N --out O          OpenMAIC standalone, pnpm links recorded
  package      --cache C --stage S --node N --components O --out OUT
                                                   assemble the runtime root and build the EXE
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import sys
import time
import urllib.request
import zipfile

SOURCE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SOURCE / 'installer'))
sys.path.insert(0, str(SOURCE / 'scripts'))

STAMP = time.monotonic()


def log(message: str) -> None:
    print(f'[{time.monotonic() - STAMP:7.1f}s] {message}', flush=True)


def release_language() -> str:
    return json.loads((SOURCE / 'RELEASE-IDENTITY.json').read_text('utf-8-sig'))['default_language']


def lp(path: Path) -> str:
    value = str(Path(path).absolute())
    return value if value.startswith('\\\\?\\') or os.name != 'nt' else '\\\\?\\' + value


def sha256(path: Path) -> str:
    with open(lp(path), 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def run(command, *, cwd=None, env=None, check=True):
    command = [str(part) for part in command]
    log('$ ' + ' '.join(command) + (f'   (cwd {cwd})' if cwd else ''))
    result = subprocess.run(command, cwd=cwd, env=env)
    if check and result.returncode:
        raise SystemExit(f'Command failed with exit code {result.returncode}: {command[0]}')
    return result.returncode


def fetch(url: str, expected: str, cache: Path, name: str | None = None) -> Path:
    """Download once into the cache and refuse any byte that does not match its pin."""
    if not url.startswith('https://') or len(expected) != 64:
        raise SystemExit('Only https downloads with a SHA-256 pin are accepted: ' + url)
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / (name or url.rsplit('/', 1)[-1])
    if target.is_file() and sha256(target) == expected:
        return target
    partial = target.with_name(target.name + '.partial')
    for attempt in range(1, 5):
        try:
            request = urllib.request.Request(url, headers={'User-Agent': 'deepsteam-ci'})
            with urllib.request.urlopen(request, timeout=120) as response, open(partial, 'wb') as output:
                shutil.copyfileobj(response, output, 4 * 1024 * 1024)
            break
        except OSError as error:
            log(f'download attempt {attempt} failed for {url}: {error}')
            if attempt == 4:
                raise
            time.sleep(5 * attempt)
    actual = sha256(partial)
    if actual != expected:
        partial.unlink()
        raise SystemExit(f'SHA-256 mismatch for {url}: expected {expected}, got {actual}')
    os.replace(partial, target)
    return target


def read_url(url: str) -> bytes:
    request = urllib.request.Request(url, headers={'User-Agent': 'deepsteam-ci'})
    for attempt in range(1, 5):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.read()
        except OSError as error:
            log(f'read attempt {attempt} failed for {url}: {error}')
            if attempt == 4:
                raise
            time.sleep(5 * attempt)


def extract(archive: Path, destination: Path, strip_top: bool = False) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as package:
        for info in package.infolist():
            parts = PurePosixPath(info.filename).parts
            if strip_top:
                parts = parts[1:]
            if not parts:
                continue
            if PurePosixPath(*parts).is_absolute() or '..' in parts or ':' in info.filename:
                raise SystemExit('Unsafe archive entry: ' + info.filename)
            target = destination.joinpath(*parts)
            if info.is_dir():
                os.makedirs(lp(target), exist_ok=True)
                continue
            os.makedirs(lp(target.parent), exist_ok=True)
            with package.open(info) as source, open(lp(target), 'wb') as output:
                shutil.copyfileobj(source, output, 4 * 1024 * 1024)


def source_names(prefix: str = '') -> list[str]:
    raw = subprocess.check_output(['git', '-C', str(SOURCE), 'ls-files', '--cached', '--others',
                                   '--exclude-standard', '-z'])
    names = sorted(set(v.decode('utf-8') for v in raw.split(b'\0') if v))
    return [n for n in names if n.startswith(prefix) and (SOURCE / n).is_file()]


def copy_file(source: Path, target: Path) -> None:
    os.makedirs(lp(target.parent), exist_ok=True)
    shutil.copy2(lp(source), lp(target))


def copy_tree(source: Path, target: Path) -> int:
    """Plain copy that refuses links; returns the file count."""
    count = 0
    for directory, dirs, files in os.walk(lp(source)):
        for name in dirs:
            if os.path.islink(os.path.join(directory, name)) or _is_junction(os.path.join(directory, name)):
                raise SystemExit('Unexpected link in plain tree: ' + os.path.join(directory, name))
        rel = os.path.relpath(directory, lp(source))
        dest = target if rel == '.' else target / rel
        os.makedirs(lp(dest), exist_ok=True)
        for name in files:
            if name.endswith(('.pyc', '.pyo')):
                continue
            shutil.copy2(os.path.join(directory, name), lp(dest / name))
            count += 1
        dirs[:] = [d for d in dirs if d != '__pycache__']
    return count


def _is_junction(path: str) -> bool:
    try:
        return bool(os.lstat(path).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except (OSError, AttributeError):
        return False


def git_status(label: str) -> None:
    out = subprocess.run(['git', '-C', str(SOURCE), 'status', '--porcelain', '--untracked-files=all'],
                         capture_output=True, text=True).stdout.strip()
    log(f'git status after {label}: ' + ('clean' if not out else '\n' + out[:4000]))


def exclude_ci_paths() -> None:
    """CI scratch inside the checkout stays out of the source identity (local exclude only)."""
    exclude = SOURCE / '.git' / 'info' / 'exclude'
    exclude.parent.mkdir(parents=True, exist_ok=True)
    rows = ['/downloads/', '/installer/r5-desktop-*/', '/reports/native-ui-runtime-build-*.json']
    current = exclude.read_text('utf-8') if exclude.is_file() else ''
    missing = [row for row in rows if row not in current.splitlines()]
    if missing:
        exclude.write_text(current + ('\n' if current and not current.endswith('\n') else '') + '\n'.join(missing) + '\n', 'utf-8')


# --------------------------------------------------------------------------- node

def vendor() -> dict:
    return json.loads((SOURCE / 'installer/vendor-runtime-manifest.json').read_text('utf-8'))


def cmd_node(args) -> None:
    pin = vendor()['node']
    archive = fetch(pin['url'], pin['sha256'], Path(args.cache))
    destination = Path(args.dest)
    if (destination / 'node.exe').is_file():
        log('node already extracted')
    else:
        extract(archive, destination, strip_top=True)
    log('node ' + subprocess.check_output([str(destination / 'node.exe'), '--version'], text=True).strip())


def cmd_browser(args) -> None:
    """The browser that DeepSteam ships, for the tests that drive one."""
    pin = vendor()['chrome']
    extract(fetch(pin['url'], pin['sha256'], Path(args.cache)), Path(args.dest))
    log('browser ' + pin['version'])


# --------------------------------------------------------------------------- python

def pypi_wheel(name: str, version: str) -> tuple[str, str, str]:
    """Exact version on PyPI; choose the CPython 3.13 Windows x64 or universal wheel."""
    meta = json.loads(read_url(f'https://pypi.org/pypi/{name}/{version}/json'))
    rows = [row for row in meta['urls'] if row['packagetype'] == 'bdist_wheel' and not row.get('yanked')]
    def rank(row):
        tags = row['filename'][:-4].split('-')[-3:]
        python, abi, platform = tags
        if platform == 'win_amd64' and ('cp313' in python.split('.')) and abi == 'cp313':
            return 0
        if platform == 'win_amd64' and abi == 'abi3':
            return 1
        if platform == 'any':
            return 2
        return 9
    rows = sorted((row for row in rows if rank(row) < 9), key=rank)
    if not rows:
        raise SystemExit(f'No Windows x64 / universal wheel for {name}=={version}')
    row = rows[0]
    url = row['url']
    if not url.startswith('https://files.pythonhosted.org/'):
        raise SystemExit('Unexpected wheel host for ' + name)
    return url, row['digests']['sha256'], row['filename']


def extra_python_pins() -> list[tuple[str, str]]:
    pins = []
    for line in (SOURCE / 'installer/document-runtime-requirements.txt').read_text('utf-8').splitlines():
        line = line.strip()
        if line and not line.startswith('#'):
            name, version = line.split('==')
            pins.append((name, version))
    for line in (SOURCE / 'requirements-demo.txt').read_text('utf-8').splitlines():
        if line.strip().lower().startswith('tzdata=='):
            pins.append(('tzdata', line.split('==')[1].strip()))
    return pins


def cmd_python(args) -> None:
    cache, stage = Path(args.cache), Path(args.stage)
    manifest = json.loads((SOURCE / 'installer/python-runtime-manifest.json').read_text('utf-8'))
    python_root = stage / 'runtime' / 'python'
    if python_root.exists():
        raise SystemExit('Portable Python already exists in this stage: ' + str(python_root))
    embed = fetch(manifest['python']['url'], manifest['python']['sha256'], cache / 'python')
    extract(embed, python_root)
    (python_root / 'Lib' / 'site-packages').mkdir(parents=True)
    # Same search order as installer/python-runtime-verification.json: the standard
    # library, the runtime, site-packages, then the installation, scripts and the
    # DeepTutor source copy (moved first at launch by scripts/deeptutor_runtime.py).
    (python_root / 'python313._pth').write_text(
        'python313.zip\n.\nLib\\site-packages\n..\\..\n..\\..\\scripts\n..\\deeptutor-packages\nimport site\n',
        encoding='utf-8')
    python = python_root / 'python.exe'
    pip_wheel = fetch(manifest['pip']['url'], manifest['pip']['sha256'], cache / 'wheels')
    common = ['install', '--no-index', '--no-deps', '--no-compile', '--no-warn-script-location',
              '--disable-pip-version-check', '--no-cache-dir']
    # Bootstrap from the pinned wheel itself (pip refuses to replace itself when started as 'pip').
    run([python, '-I', '-c', 'import runpy, sys; sys.path.insert(0, sys.argv[1]); '
         'sys.argv = ["pip-bootstrap"] + sys.argv[2:]; runpy.run_module("pip", run_name="__main__")',
         pip_wheel, *common, pip_wheel])
    wheels = [fetch(row['url'], row['sha256'], cache / 'wheels') for row in manifest['packages']]
    extras = []
    normalize = lambda value: value.lower().replace('_', '-')
    pinned = {normalize(row['name']): row['version'] for row in manifest['packages']}
    for name, version in extra_python_pins():
        if normalize(name) in pinned:
            if pinned[normalize(name)] != version:
                raise SystemExit(f'Conflicting pins for {name}: {pinned[normalize(name)]} and {version}')
            continue
        url, digest, filename = pypi_wheel(name, version)
        log(f'pinned extra {name}=={version}: {filename} sha256 {digest}')
        extras.append(fetch(url, digest, cache / 'wheels', filename))
    requirements = cache / 'ci-wheel-list.txt'
    requirements.write_text('\n'.join(str(p) for p in wheels + extras) + '\n', 'utf-8')
    run([python, '-I', '-m', 'pip', *common, '-r', requirements])
    run([python, '-I', '-m', 'pip', 'check', '--disable-pip-version-check'], check=False)
    site = python_root / 'Lib' / 'site-packages'
    if not (python_root / 'msvcp140.dll').is_file():
        # Embedded Python lacks the C++ runtime; the faiss wheel carries the official copy.
        found = sorted(p for p in site.rglob('msvcp140*.dll') if 'faiss' in p.as_posix().lower())
        if found:
            shutil.copy2(found[0], python_root / 'msvcp140.dll')
            log('copied C++ runtime beside python.exe from ' + found[0].relative_to(stage).as_posix())
        else:
            log('WARNING: no msvcp140 DLL found in the faiss wheel')
    # DeepSteam's modified DeepTutor source replaces the wheel package in both places.
    names = source_names('upstream/DeepTutor/deeptutor/')
    shutil.rmtree(lp(site / 'deeptutor'))
    for target_root in (site, stage / 'runtime' / 'deeptutor-packages'):
        for name in names:
            copy_file(SOURCE / name, target_root / name.removeprefix('upstream/DeepTutor/'))
    log(f'DeepTutor source overlay: {len(names)} files')
    # Pinned tokenizer tables (scripts/offline_tokenizer.py) for offline token counts.
    import offline_tokenizer
    tables = stage / 'runtime' / 'tiktoken-cache'
    tables.mkdir(parents=True, exist_ok=True)
    for table_name, url, digest in offline_tokenizer.TABLES:
        cached = fetch(url, digest, cache / 'tiktoken', table_name)
        shutil.copy2(cached, tables / offline_tokenizer.cache_key(url))
    run([python, '-I', '-B', '-c', 'import sys, deeptutor, fastapi, uvicorn, psutil, PIL, pymupdf, faiss, tiktoken, tzdata; '
         'print(sys.version); print(deeptutor.__file__)'], cwd=stage)


# --------------------------------------------------------------------------- shared build helpers

def stage_python(stage: Path) -> Path:
    path = stage / 'runtime' / 'python' / 'python.exe'
    if not path.is_file():
        raise SystemExit('Build the portable Python first: ' + str(path))
    return path


def node_env(node: Path, base: dict | None = None) -> dict:
    env = dict(os.environ if base is None else base)
    env['PATH'] = str(node.parent) + os.pathsep + env.get('PATH', '')
    env['DEEPSTEAM_NODE'] = str(node)
    env['NEXT_TELEMETRY_DISABLED'] = '1'
    env.setdefault('npm_config_audit', 'false')
    env.setdefault('npm_config_fund', 'false')
    env['npm_config_registry'] = 'https://registry.npmjs.org/'
    env['COREPACK_NPM_REGISTRY'] = env['npm_config_registry']
    return env


def npm_ci(node: Path, folder: Path, *extra) -> None:
    run([node.parent / 'npm.cmd', 'ci', '--no-audit', '--no-fund', *extra], cwd=folder, env=node_env(node))


def identity(prefix: str) -> dict:
    import release_runtime_binding
    return release_runtime_binding.component_identity(SOURCE, prefix)


def image_cache_policy(stage: Path, server: Path) -> dict:
    import stage_frontend_payload
    stage_frontend_payload.STAGE = stage
    return stage_frontend_payload.configure_next_image_cache(server)


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), 'utf-8')


def pack(folder: Path, archive: Path, links: list | None = None) -> None:
    """One-file transfer between jobs; pnpm links travel as a list, not as files."""
    archive.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as package:
        for directory, dirs, files in os.walk(lp(folder)):
            for name in list(dirs):
                if _is_junction(os.path.join(directory, name)):
                    raise SystemExit('Pack found an unrecorded link: ' + os.path.join(directory, name))
            for name in files:
                full = os.path.join(directory, name)
                rel = os.path.relpath(full, lp(folder)).replace('\\', '/')
                package.write(full, rel)
                count += 1
        package.writestr('.ci-links.json', json.dumps(links or []))
    log(f'packed {count} files into {archive} ({archive.stat().st_size // 1048576} MiB)')


# --------------------------------------------------------------------------- web

def cmd_web(args) -> None:
    stage, node, out = Path(args.stage), Path(args.node), Path(args.out)
    python = stage_python(stage)
    exclude_ci_paths()
    web = SOURCE / 'upstream/DeepTutor/web'
    before = identity('upstream/DeepTutor/web/')
    npm_ci(node, web)
    git_status('web npm ci')
    started = time.monotonic()
    code = run([python, '-I', '-B', SOURCE / 'scripts/deeptutor_frontend_build.py', '--auth-enabled', 'false'],
               cwd=SOURCE, env=node_env(node), check=False)
    if code:
        log_file = SOURCE / 'logs/native-ui-build.log'
        if log_file.is_file():
            print(log_file.read_text('utf-8', errors='replace')[-20000:])
        raise SystemExit('DeepTutor frontend build failed')
    after = identity('upstream/DeepTutor/web/')
    git_status('web build')
    reports = sorted((SOURCE / 'reports').glob('native-ui-runtime-build-*.json'))
    report = json.loads(reports[-1].read_text('utf-8'))
    build_id = report['build_id']
    built = Path(report['root'])
    workspace = out / 'tree'
    target = workspace / 'runtime' / 'native-frontends' / build_id
    files = copy_tree(built, target)
    manifest = dict(report)
    manifest['root'] = 'runtime/native-frontends/' + build_id
    manifest['server'] = manifest['root'] + '/server.js'
    write_json(workspace / 'runtime' / 'native-frontend.json', manifest)
    policy = image_cache_policy(workspace, target / 'server.js')
    next_ids = list(target.rglob('BUILD_ID'))
    if len(next_ids) != 1:
        raise SystemExit('Expected one Next BUILD_ID in the frontend output, found %d' % len(next_ids))
    receipt = {'component': 'frontend', 'source': before, 'source_after': after, 'exit_code': 0,
               'build_id': next_ids[0].read_text('utf-8').strip(), 'native_build_id': build_id,
               'default_language': release_language(), 'elapsed_seconds': round(time.monotonic() - started, 1),
               'builder': 'scripts/deeptutor_frontend_build.py (CI)', 'generated_entry_modification': policy,
               'output_roots': ['runtime/native-frontends/' + build_id + '/']}
    write_json(workspace / 'ci-receipts' / 'frontend.json', receipt)
    log(f'frontend {build_id}: {files} files')
    pack(workspace, out / 'component-web.zip')


# --------------------------------------------------------------------------- classroom

def map_link(resolved: Path, mappings) -> Path:
    for source_root, target_root in mappings:
        try:
            return target_root / resolved.relative_to(source_root)
        except ValueError:
            continue
    raise SystemExit('Link points outside the build tree: ' + str(resolved))


def copy_with_links(source: Path, target: Path, mappings, links: list, pending: list, workspace: Path,
                    excludes=()) -> None:
    os.makedirs(lp(target), exist_ok=True)
    for entry in os.scandir(lp(source)):
        if entry.name in excludes or entry.name in {'.git', '__pycache__', '.env', '.env.local', '.env.production'}:
            continue
        src = source / entry.name
        dest = target / entry.name
        info = entry.stat(follow_symlinks=False)
        if entry.is_symlink() or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            resolved = Path(os.path.realpath(lp(src)).removeprefix('\\\\?\\'))
            if os.path.isdir(lp(resolved)):
                mapped = map_link(resolved, mappings)
                links.append({'path': dest.relative_to(workspace).as_posix(),
                              'target': mapped.relative_to(workspace).as_posix()})
                pending.append((resolved, mapped))
            else:
                copy_file(resolved, dest)
            continue
        if entry.is_dir(follow_symlinks=False):
            copy_with_links(src, dest, mappings, links, pending, workspace)
        elif entry.is_file(follow_symlinks=False):
            shutil.copy2(lp(src), lp(dest))


def cmd_classroom(args) -> None:
    stage, node, out = Path(args.stage), Path(args.node), Path(args.out)
    python = stage_python(stage)
    exclude_ci_paths()
    openmaic = SOURCE / 'upstream/OpenMAIC'
    before = identity('upstream/OpenMAIC/')
    env = node_env(node)
    env['COREPACK_ENABLE_DOWNLOAD_PROMPT'] = '0'
    env['COREPACK_HOME'] = str(Path(args.cache) / 'corepack')
    shims = Path(args.cache).parent / 'corepack-bin'
    shims.mkdir(parents=True, exist_ok=True)
    run([node, node.parent / 'node_modules/corepack/dist/corepack.js', 'enable', '--install-directory', shims, 'pnpm'], env=env)
    env['PATH'] = str(shims) + os.pathsep + env['PATH']
    pnpm = shims / 'pnpm.cmd'
    run([pnpm, '--version'], cwd=openmaic, env=env)
    run([pnpm, 'install', '--frozen-lockfile'], cwd=openmaic, env=env)
    git_status('OpenMAIC install')
    # The service's own launch environment (scripts/openmaic_runtime.py) also builds the app,
    # so compiled-in public flags match what the installed service runs with.
    dumped = subprocess.check_output([python, '-I', '-B', '-c',
        'import json,sys; sys.path.insert(0, sys.argv[1]); import openmaic_runtime as o; print(json.dumps(o.environment()))',
        str(SOURCE / 'scripts')], cwd=SOURCE, env=env, text=True)
    build_env = json.loads(dumped.strip().splitlines()[-1])
    build_env['PATH'] = env['PATH']
    for key in ('COREPACK_HOME', 'COREPACK_ENABLE_DOWNLOAD_PROMPT', 'COREPACK_NPM_REGISTRY', 'DEEPSTEAM_NODE', 'npm_config_registry'):
        build_env[key] = env[key]
    started = time.monotonic()
    run([pnpm, 'run', 'build'], cwd=openmaic, env=build_env)
    after = identity('upstream/OpenMAIC/')
    git_status('OpenMAIC build')
    standalone = openmaic / '.next' / 'standalone'
    if not (standalone / 'server.js').is_file():
        raise SystemExit('OpenMAIC build produced no standalone server')
    workspace = out / 'tree'
    target = workspace / 'runtime' / 'openmaic-standalone'
    mappings = [(standalone.resolve(), target), (openmaic.resolve(), target)]
    links, pending = [], []
    copy_with_links(standalone, target, mappings, links, pending, workspace, excludes={'data'})
    copy_with_links(openmaic / '.next' / 'static', target / '.next' / 'static', mappings, links, pending, workspace)
    copy_with_links(openmaic / 'public', target / 'public', mappings, links, pending, workspace)
    # The PowerPoint worker runs from its own file, outside the bundle (ADR 0028).
    for name in ('linkedom', '@openmaic/importer'):
        resolved = Path(os.path.realpath(lp(openmaic / 'node_modules' / name)).removeprefix('\\\\?\\'))
        mapped = map_link(resolved, mappings)
        links.append({'path': (target / 'node_modules' / name).relative_to(workspace).as_posix(),
                      'target': mapped.relative_to(workspace).as_posix()})
        pending.append((resolved, mapped))
    # A traced package may omit a directory that a link still names: copy that target.
    cursor = 0
    while cursor < len(pending):
        resolved, mapped = pending[cursor]
        cursor += 1
        if not os.path.isdir(lp(mapped)):
            copy_with_links(resolved, mapped, mappings, links, pending, workspace)
    unique = {row['path']: row for row in links}
    for row in unique.values():
        if not os.path.isdir(lp(workspace / row['target'])):
            raise SystemExit('Missing link target in staged classroom: ' + json.dumps(row))
    import stage_frontend_payload
    stage_frontend_payload.STAGE = workspace
    sharp = stage_frontend_payload.supplement_sharp_native_libs()
    # The generated-entry check follows recorded links through installer/junctions.json.
    recorded = workspace / 'installer' / 'junctions.json'
    write_json(recorded, list(unique.values()))
    policy = stage_frontend_payload.configure_next_image_cache(target / 'server.js')
    recorded.unlink()
    recorded.parent.rmdir()
    build_id = (target / '.next' / 'BUILD_ID').read_text('utf-8').strip()
    receipt = {'component': 'classroom', 'source': before, 'source_after': after, 'exit_code': 0,
               'build_id': build_id, 'default_language': release_language(),
               'elapsed_seconds': round(time.monotonic() - started, 1),
               'builder': 'pnpm run build with scripts/openmaic_runtime.py environment (CI)',
               'sharp_native_libs': sharp, 'generated_entry_modification': policy,
               # .next/node_modules holds Turbopack's links to external packages, so the
               # receipt lists the compiled server/static trees plus the files beside them.
               'output_roots': ['runtime/openmaic-standalone/.next/server/',
                                'runtime/openmaic-standalone/.next/static/']}
    write_json(workspace / 'ci-receipts' / 'classroom.json', receipt)
    log(f'OpenMAIC {build_id}: {len(unique)} pnpm links recorded')
    pack(workspace, out / 'component-classroom.zip', list(unique.values()))


# --------------------------------------------------------------------------- package

def unpack(archive: Path, stage: Path) -> list:
    with zipfile.ZipFile(archive) as package:
        links = json.loads(package.read('.ci-links.json'))
        for info in package.infolist():
            if info.filename == '.ci-links.json':
                continue
            parts = PurePosixPath(info.filename).parts
            if '..' in parts or PurePosixPath(info.filename).is_absolute() or ':' in info.filename:
                raise SystemExit('Unsafe component entry: ' + info.filename)
            target = stage.joinpath(*parts)
            os.makedirs(lp(target.parent), exist_ok=True)
            with package.open(info) as source, open(lp(target), 'xb') as output:
                shutil.copyfileobj(source, output, 4 * 1024 * 1024)
    return links


def create_links(stage: Path, links: list) -> None:
    import _winapi
    for row in sorted(links, key=lambda r: (len(PurePosixPath(r['path']).parts), r['path'])):
        link, target = stage / row['path'], stage / row['target']
        if not os.path.isdir(lp(target)):
            raise SystemExit('Link target missing: ' + row['target'])
        if os.path.lexists(lp(link)):
            raise SystemExit('Link path already exists as a file or folder: ' + row['path'])
        os.makedirs(lp(link.parent), exist_ok=True)
        _winapi.CreateJunction(str(target), lp(link))
    log(f'created {len(links)} contained junctions')


def outputs_for(stage: Path, roots: list[str], extra: list[str]) -> list[dict]:
    rows = []
    names = set(extra)
    for root in roots:
        for directory, dirs, files in os.walk(lp(stage / root)):
            for name in files:
                full = os.path.join(directory, name)
                names.add(os.path.relpath(full, lp(stage)).replace('\\', '/'))
    for name in sorted(names):
        path = stage / name
        rows.append({'path': name, 'bytes': os.stat(lp(path)).st_size, 'sha256': sha256(path)})
    return rows


def build_ffmpeg(cache: Path, stage: Path) -> dict:
    """Same publisher and checksum rule as scripts/render_runtime.py bootstrap, pinned by CI env."""
    version = os.environ.get('FFMPEG_VERSION', '').strip()
    pinned = os.environ.get('FFMPEG_SHA256', '').strip().lower()
    if version and pinned:
        url = f'https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-{version}-essentials_build.zip'
        try:
            archive = fetch(url, pinned, cache / 'ffmpeg')
        except Exception as error:
            log(f'versioned FFmpeg package unavailable ({error}); trying the release alias with the same pin')
            url = 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip'
            archive = fetch(url, pinned, cache / 'ffmpeg', f'ffmpeg-{version}-essentials_build.zip')
        digest = pinned
    else:
        url = 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip'
        digest = read_url(url + '.sha256').decode().split()[0].lower()
        archive = fetch(url, digest, cache / 'ffmpeg')
        log(f'UNPINNED FFmpeg release-essentials, publisher sha256 {digest}; pin FFMPEG_VERSION/FFMPEG_SHA256')
    work = cache / 'ffmpeg-extract'
    shutil.rmtree(lp(work), ignore_errors=True)
    extract(archive, work)
    found = list(work.glob('*/bin/ffmpeg.exe'))
    if len(found) != 1:
        raise SystemExit('Expected one FFmpeg distribution in the archive')
    root = found[0].parent.parent
    target = stage / 'runtime' / 'ffmpeg'
    (target / 'bin').mkdir(parents=True)
    for name in ('ffmpeg.exe', 'ffprobe.exe'):
        shutil.copy2(root / 'bin' / name, target / 'bin' / name)
    for path in root.iterdir():
        if path.is_file():
            shutil.copy2(path, target / path.name)
    first = subprocess.check_output([str(target / 'bin/ffmpeg.exe'), '-version'], text=True).splitlines()[0]
    provenance = {'source': url, 'source_discovery': 'https://ffmpeg.org/download.html', 'sha256': digest,
                  'archive_folder': root.name, 'version': first, 'path': 'runtime/ffmpeg/bin/ffmpeg.exe',
                  'license': 'Gyan essentials GPLv3; LICENSE and README retained beside the binaries'}
    write_json(target / 'PROVENANCE.json', provenance)
    log('FFmpeg: ' + first + f' ({root.name}, sha256 {digest})')
    return provenance


def cmd_package(args) -> None:
    cache, stage, node, components, out = (Path(args.cache), Path(args.stage), Path(args.node),
                                            Path(args.components), Path(args.out))
    python = stage_python(stage)
    exclude_ci_paths()
    # 1. Installation-relative program files: every source the checkout tracks, minus upstream trees.
    names = [n for n in source_names() if not n.startswith(('upstream/', '.github/'))]
    for name in names:
        target = stage / name
        if not target.exists():
            copy_file(SOURCE / name, target)
    log(f'copied {len(names)} program files')
    # 2. Bundled Node, browser for video rendering, FFmpeg.
    copy_tree(node.parent, stage / 'runtime' / 'node')
    pins = vendor()
    chrome = fetch(pins['chrome']['url'], pins['chrome']['sha256'], cache / 'chrome')
    extract(chrome, stage / 'runtime' / 'chromium')
    if not (stage / 'runtime/chromium/chrome-win64/chrome.exe').is_file():
        raise SystemExit('Chrome for Testing archive layout changed')
    build_ffmpeg(cache, stage)
    # 3. Harness: locked npm tree, rebuilt from the pinned modified source, then staged.
    harness = SOURCE / 'integration/harness'
    npm_ci(node, harness)
    run([node, harness / 'compile_pinned_source.mjs'], cwd=harness, env=node_env(node))
    run([python, '-I', '-B', harness / 'build_runtime.py'], cwd=SOURCE, env=node_env(node))
    git_status('harness build')
    built = SOURCE / 'runtime' / 'harness'
    shutil.copytree(lp(built), lp(stage / 'runtime' / 'harness'), symlinks=False)
    generated = stage / 'runtime/harness/dependency-manifest.json'
    tracked = harness / 'dependency-manifest.json'
    if generated.read_bytes() != tracked.read_bytes():
        log('NOTE: regenerated Harness dependency-manifest.json differs from the tracked copy:')
        run(['git', '--no-pager', 'diff', '--no-index', '--ignore-cr-at-eol', '-U0', tracked, generated], check=False)
    # 4. Video renderer: production dependencies from its npm lock file.
    render = SOURCE / 'upstream/OpenMAIC/render-service'
    npm_ci(node, render, '--omit=dev')
    render_target = stage / 'runtime' / 'render-service'
    for directory in ('src', 'scripts', 'node_modules'):
        copy_tree(render / directory, render_target / directory)
    for name in ('package.json', 'package-lock.json', 'pnpm-lock.yaml', 'tsconfig.json', 'README.md',
                 'WINDOWS-EDUAGENT.md', 'resource-config.example.json'):
        if (render / name).is_file():
            copy_file(render / name, render_target / name)
    copy_file(SOURCE / 'upstream/OpenMAIC/LICENSE', render_target / 'LICENSE')
    # The slide preview's browser code, so that no start has to bundle it (ADR 0027).
    run([node, render / 'node_modules/tsx/dist/cli.mjs', render / 'scripts/build-slide-client.ts',
         render_target / 'preview-slide-client.js'], cwd=render, env=node_env(node))
    # The classroom server loads its embedded database from here by path (ADR 0028).
    database = SOURCE / 'runtime-dependencies/pglite'
    npm_ci(node, database, '--omit=dev')
    copy_tree(database, stage / 'runtime' / 'pglite')
    # 5. Desktop shell: pinned Electron archive, locked ASAR tool, verified app.asar.
    import build_desktop_runtime
    electron = fetch('https://github.com/electron/electron/releases/download/v44.7.0/electron-v44.7.0-win32-x64.zip',
                     build_desktop_runtime.ELECTRON_SHA, cache / 'electron')
    (SOURCE / 'downloads').mkdir(exist_ok=True)
    shutil.copy2(electron, build_desktop_runtime.ARCHIVE)
    npm_ci(node, SOURCE / 'installer/desktop-build-tools')
    artifact = SOURCE / 'installer' / 'r5-desktop-ci'
    shutil.rmtree(lp(artifact), ignore_errors=True)
    run([python, '-I', '-B', SOURCE / 'installer/build_desktop_runtime.py', '--artifact-name', 'r5-desktop-ci',
         '--node', node], cwd=SOURCE, env=node_env(node))
    shutil.move(lp(artifact / 'runtime' / 'desktop'), lp(stage / 'runtime' / 'desktop'))
    # 6. Compiled UI components from their jobs.
    links = []
    receipts = []
    for name in ('component-web.zip', 'component-classroom.zip'):
        links += unpack(components / name, stage)
    # Drop third-party files nothing loads (ADR 0027) before links and receipts describe the tree.
    import unused_payload
    unused = unused_payload.prune(stage)
    for reason, row in sorted(unused.items(), key=lambda item: -item[1]['bytes']):
        log(f"unused: {row['files']} files, {row['bytes'] / 1e6:.1f} MB: {reason}")
    log(f"removed {sum(r['files'] for r in unused.values())} unused files, "
        f"{sum(r['bytes'] for r in unused.values()) / 1e6:.0f} MB")
    create_links(stage, links)
    run([node, SOURCE / '.github/ci/runtime_modules.mjs', stage])
    for name in ('frontend', 'classroom'):
        receipt = json.loads((stage / 'ci-receipts' / (name + '.json')).read_text('utf-8'))
        extra = []
        if name == 'classroom':
            compiled = stage / 'runtime/openmaic-standalone/.next'
            extra = ['runtime/openmaic-standalone/server.js'] + [
                'runtime/openmaic-standalone/.next/' + entry.name for entry in os.scandir(lp(compiled))
                if entry.is_file(follow_symlinks=False)]
        receipt['outputs'] = outputs_for(stage, receipt['output_roots'], extra)
        receipts.append(receipt)
    shutil.rmtree(stage / 'ci-receipts')
    # 7. Licenses that accompany the compiled components.
    for source, target in (('upstream/DeepTutor/LICENSE', 'licenses/DeepTutor-LICENSE'),
                           ('upstream/DeepTutor/THIRD_PARTY_NOTICES.md', 'licenses/DeepTutor-THIRD_PARTY_NOTICES.md'),
                           ('upstream/OpenMAIC/LICENSE', 'licenses/OpenMAIC-LICENSE')):
        copy_file(SOURCE / source, stage / target)
    # 8. Every application source mapped by installer/release_runtime_binding.py is the checkout's bytes.
    import release_runtime_binding
    synced = 0
    for row in release_runtime_binding.direct_map(source_names()):
        source = SOURCE / row['source']
        if not source.is_file():
            continue
        target = stage / row['runtime']
        if not target.is_file() or sha256(target) != sha256(source):
            if row['runtime'] != row['source']:
                log(('updated ' if target.is_file() else 'added ') + row['runtime'])
            copy_file(source, target)
            synced += 1
    log(f'synchronized {synced} mapped application files')
    write_json(stage / 'installer' / 'compiled-source.json',
               {'schema': 1, 'builder': '.github/ci/windows_build.py', 'components': receipts,
                'dependencies_reused': False, 'clean_checkout': True})
    # 9. Build the candidate EXE with the project's own builder and the bundled Python.
    #    With a signing step configured (DEEPSTEAM_SIGNER, see windows_sign.ps1), our own
    #    desktop executable, the installed launcher copy and the installer are signed.
    candidate = out / 'DeepSteam.candidate'
    signer = os.environ.get('DEEPSTEAM_SIGNER', '')
    signing = ['--signer', signer] if signer else []
    if signer:
        # Windows PowerShell 5.1 with its own module path (a PowerShell 7 parent's breaks Cert:).
        env = {key: value for key, value in os.environ.items() if key.upper() != 'PSMODULEPATH'}
        run(['powershell', '-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', signer,
             '-Path', stage / 'runtime/desktop/DeepSteam Desktop.exe', '-OnlyIfUnsigned'], env=env)
    run([python, '-I', '-B', SOURCE / 'installer/build_standalone_release.py', '--candidate-only',
         '--source-root', SOURCE, '--runtime-root', stage, '--out', candidate, *signing], cwd=SOURCE)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('node', 'browser'):
        p = sub.add_parser(name); p.add_argument('--cache', required=True); p.add_argument('--dest', required=True)
    p = sub.add_parser('python'); p.add_argument('--cache', required=True); p.add_argument('--stage', required=True)
    for name in ('web', 'classroom'):
        p = sub.add_parser(name)
        p.add_argument('--cache', required=True); p.add_argument('--stage', required=True)
        p.add_argument('--node', required=True); p.add_argument('--out', required=True)
    p = sub.add_parser('package')
    for option in ('--cache', '--stage', '--node', '--components', '--out'):
        p.add_argument(option, required=True)
    args = parser.parse_args()
    {'node': cmd_node, 'browser': cmd_browser, 'python': cmd_python, 'web': cmd_web, 'classroom': cmd_classroom,
     'package': cmd_package}[args.command](args)
    log('done: ' + args.command)


if __name__ == '__main__':
    main()
