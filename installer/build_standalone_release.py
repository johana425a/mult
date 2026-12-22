"""Build the DeepSteam Windows installer (EXE) from this standalone installation.

Run with the bundled Python:  runtime\\python\\python.exe -I -B installer\\build_standalone_release.py ...

  --dry-run   inventory only: what would be packaged, what is excluded, junctions,
              anything that looks private. Nothing is written except the report.
  --candidate-only --source-root <checkout>
              build an UNRELEASED candidate and run installer self-test. Only
              release_gate.py promote can create an accepted delivery directory.

Only program files are packaged. Personal state (DeepTutor home with model keys,
workspaces, chats, classrooms, Harness sessions and tokens, the desktop browser
profile with site logins, logs, caches, reports) never enters the payload; the
installed copy creates empty data on first launch (installer/prepare_install.py).
The installation itself is never modified.
"""
from __future__ import annotations
import argparse, hashlib, json, os, shutil, stat, struct, subprocess, sys, tempfile, time, zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'installer'))
import release_gate
CSC = Path(r'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe')
TRAILER_MAGIC = b'DeepSteamZip64v1'
BOOT_MAGIC = b'DeepSteamBoot001'
# Room for the trailer and an Authenticode certificate table added after the build.
MAX_PE_BYTES = 4 * 1024**3 - 65536 - 64

# Personal or machine state: excluded wherever the program writes it.
EXCLUDED_DIRS = {
    'data', 'logs', 'cache', 'reports', 'patches', '_repair-kit',
    'installer/app-payload', 'installer/releases',
    'runtime/deeptutor-home', 'runtime/harness-state', 'runtime/desktop-profile',
    'runtime/desktop-claims', 'runtime/document-jobs', 'runtime/temp', 'runtime/local-qwen',
    'runtime/openmaic-standalone/data', 'runtime/openmaic-standalone/%SystemDrive%',
    'runtime/render-service/.local',
}
EXCLUDED_DIR_NAMES = {'__pycache__', '.pytest_cache'}
EXCLUDED_FILES = {
    '.deepsteam-installed', '.deepsteam-installing', '.deepsteam-uninstall-id',
    '.deepsteam-uninstall-manifest', '.deepsteam-uninstall-manifest.json',
    'deepsteam-storage.json', 'PORTABLE-MANIFEST.sha256',
    'CLAUDE-CODEX-协作.md', 'DeepSteam.exe', 'Uninstall-DeepSteam.exe',
    'installer/payload-manifest.json', 'installer/junctions.json', 'installer/uninstall-manifest.json',
    'installer/release-source.json',
    'runtime/deeptutor-processes.json', 'runtime/openmaic-process.json', 'runtime/portal-process.json',
    'runtime/video-follow-cache-version',
}
INCLUDED_EXCEPTIONS = {'reports/demo-lesson-video.mp4'}
EXCLUDED_SUFFIXES = ('.pyc', '.pyo', '.partial', '.tmp', '.log', '.sqlite3', '.sqlite3-wal', '.sqlite3-shm', '.db-journal')
STORED_SUFFIXES = ('.zip', '.gz', '.7z', '.png', '.jpg', '.jpeg', '.gif', '.webp', '.mp4', '.mp3', '.woff', '.woff2',
                   '.gguf', '.onnx', '.safetensors', '.bin', '.pt', '.pak', '.asar')
SUSPICIOUS_NAMES = ('credential', 'cookie', 'secret', 'token', 'auth.json', 'login data', 'web data', 'history', '.env')


def native(path: Path) -> str:
    value = str(path)
    return value if value.startswith('\\\\?\\') else '\\\\?\\' + value


def rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def is_reparse(entry) -> bool:
    try:
        return bool(entry.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return False


def active_frontend() -> str:
    manifest = json.loads((ROOT / 'runtime' / 'native-frontend.json').read_text('utf-8'))
    return PurePosixPath(manifest['root'].replace('\\', '/')).as_posix()


def scan():
    frontend = active_frontend()
    files, links, excluded, suspicious = [], [], {}, []
    def skip(path, reason):
        excluded[reason] = excluded.get(reason, 0) + 1
    stack = [ROOT]
    while stack:
        folder = stack.pop()
        with os.scandir(native(folder)) as entries:
            for entry in entries:
                path = folder / entry.name
                r = rel(path)
                if is_reparse(entry):
                    if any(r == d or r.startswith(d + '/') for d in EXCLUDED_DIRS):
                        skip(r, 'link inside excluded state'); continue
                    target = os.readlink(native(path))
                    target = target[4:] if target.startswith('\\\\?\\') else target
                    tpath = Path(target)
                    try:
                        trel = tpath.resolve().relative_to(ROOT.resolve()).as_posix()
                    except ValueError:
                        raise RuntimeError('Link points outside the installation: ' + r + ' -> ' + target)
                    links.append({'path': r, 'target': trel}); continue
                if entry.is_dir(follow_symlinks=False):
                    if (entry.name in EXCLUDED_DIR_NAMES or r in EXCLUDED_DIRS
                            or (r.startswith('runtime/native-frontends/') and r.count('/') == 2 and r != frontend)
                            or r.endswith('/.next/cache')):
                        if not (r == 'reports'):
                            skip(r, 'state, cache or inactive build'); continue
                    stack.append(path); continue
                if r.startswith('reports/') and r not in INCLUDED_EXCEPTIONS:
                    skip(r, 'reports'); continue
                name = entry.name
                if (r in EXCLUDED_FILES or name.endswith(EXCLUDED_SUFFIXES) or name == '.env' or name.startswith('.env.')
                        or (r.startswith('runtime/') and r.count('/') == 1 and name.startswith('native-frontend-before'))
                        or (r.startswith('runtime/render-service/') and name == 'process.json')):
                    skip(r, 'state or generated file'); continue
                size = entry.stat(follow_symlinks=False).st_size
                low = r.lower()
                if any(s in name.lower() for s in SUSPICIOUS_NAMES) and '/node_modules/' not in low and '/site-packages/' not in low \
                        and '/lib/' not in low and '/.next' not in low and '/static/' not in low:
                    suspicious.append(r)
                files.append((r, path, size))
    files.sort(key=lambda row: row[0])
    links.sort(key=lambda row: row['path'])
    return files, links, excluded, suspicious, frontend


def summarize(files):
    by_top = {}
    for r, _, size in files:
        top = '/'.join(r.split('/')[:2]) if r.startswith('runtime/') else r.split('/')[0]
        count, total = by_top.get(top, (0, 0)); by_top[top] = (count + 1, total + size)
    return {k: {'files': v[0], 'mb': round(v[1] / 1048576, 1)} for k, v in sorted(by_top.items(), key=lambda kv: -kv[1][1])}


def program_version() -> str:
    source = (ROOT / 'installer' / 'DeepSteamSetup.cs').read_text('utf-8')
    marker = 'internal const string Version = "'
    i = source.index(marker) + len(marker)
    return source[i:source.index('"', i)]


def compile_exe(dest: Path):
    subprocess.run([str(CSC), '/nologo', '/target:winexe', '/platform:x64', '/optimize+', '/codepage:65001',
                    '/reference:System.Windows.Forms.dll', '/reference:System.Drawing.dll',
                    '/reference:System.IO.Compression.dll', '/reference:System.IO.Compression.FileSystem.dll',
                    '/reference:System.Runtime.Serialization.dll',
                    '/win32manifest:' + str(ROOT / 'installer' / 'DeepSteam.manifest'),
                    '/win32icon:' + str(ROOT / 'DeepSteam.ico'),
                    '/resource:' + str(ROOT / 'installer' / 'DeepSteamSetup.cs') + ',DeepSteamSetup.cs',
                    '/out:' + str(dest), str(ROOT / 'installer' / 'DeepSteamSetup.cs'), str(ROOT / 'installer' / 'SetupText.cs')],
                   check=True, creationflags=0x08000000)


def sign_file(signer: str | None, path: Path, log) -> None:
    """Sign one PE in place with the CI signing script (Authenticode, timestamped)."""
    if not signer:
        return
    log('signing ' + path.name)
    powershell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    # A PowerShell 7 parent's module path breaks Windows PowerShell 5.1's certificate drive.
    env = {key: value for key, value in os.environ.items() if key.upper() != 'PSMODULEPATH'}
    subprocess.run([str(powershell), '-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                    '-File', signer, '-Path', str(path)], check=True, timeout=1800, env=env)


def append_payload(exe: Path, bootstrap: bytes, archive: Path, zip_bytes: int, zip_sha: str) -> None:
    """EXE layout: program | copy of the program | boot record | Zip64 payload | trailer.

    The copy (signed on its own when signing is configured) becomes DeepSteam.exe and
    Uninstall-DeepSteam.exe after installation. Both 64-byte records carry SHA-256."""
    with open(exe, 'ab') as output, open(archive, 'rb') as payload_stream:
        boot_offset = output.tell()
        output.write(bootstrap)
        output.write(struct.pack('<16sQQ32s', BOOT_MAGIC, boot_offset, len(bootstrap), hashlib.sha256(bootstrap).digest()))
        offset = output.tell()
        while block := payload_stream.read(8 * 1024 * 1024): output.write(block)
        output.write(struct.pack('<16sQQ32s', TRAILER_MAGIC, offset, zip_bytes, bytes.fromhex(zip_sha)))


def build_zip(files, links, version, archive: Path, log, source_binding=None):
    rows = []
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, allowZip64=True, compresslevel=6) as package:
        for index, (r, path, size) in enumerate(files):
            digest = hashlib.sha256()
            info = zipfile.ZipInfo(r, date_time=time.localtime(os.stat(native(path)).st_mtime)[:6])
            info.compress_type = zipfile.ZIP_STORED if r.lower().endswith(STORED_SUFFIXES) else zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            with open(native(path), 'rb') as source, package.open(info, 'w', force_zip64=size > 2**31) as target:
                while block := source.read(4 * 1024 * 1024):
                    digest.update(block); target.write(block)
            rows.append({'path': r, 'bytes': size, 'sha256': digest.hexdigest()})
            if index % 2000 == 0:
                log(f'  packed {index}/{len(files)}')
        if source_binding is not None:
            data = json.dumps(source_binding, ensure_ascii=False, indent=2).encode('utf-8')
            package.writestr('installer/release-source.json', data)
            rows.append({'path': 'installer/release-source.json', 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
        manifest = {'product': 'DeepSteam', 'version': version, 'created_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
                    'source': 'standalone installation', 'user_data_copied': False, 'credentials_copied': False,
                    'files': rows}
        package.writestr('installer/payload-manifest.json', json.dumps(manifest, ensure_ascii=False, indent=1))
        package.writestr('installer/junctions.json', json.dumps(links, ensure_ascii=False, indent=2))
    return rows


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        while block := stream.read(8 * 1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def main():
    global ROOT
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', default=str(ROOT.parent / 'DeepSteam-Candidates' / 'unreleased.candidate'))
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--candidate-only', action='store_true')
    parser.add_argument('--source-root', help='Exact source checkout to bind to this candidate')
    parser.add_argument('--runtime-root', help='Complete staged runtime; defaults to the containing installation')
    parser.add_argument('--signer', help='PowerShell script that Authenticode-signs the file given as -Path; unsigned without it')
    args = parser.parse_args()
    if args.runtime_root:
        ROOT = Path(args.runtime_root).resolve(strict=True)
    if not args.dry_run and (not args.candidate_only or not args.source_root):
        parser.error('Direct release is disabled. Use --candidate-only --source-root, then run all acceptance and release_gate.py promote.')
    if not args.dry_run and not Path(args.out).name.endswith('.candidate'):
        parser.error('Unreleased build output must have a .candidate directory suffix')
    source = release_gate.source_identity(args.source_root) if not args.dry_run else None
    source_binding = release_gate.runtime_binding(Path(args.source_root), ROOT) if not args.dry_run else None
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    report_path = out / ('dry-run-report.json' if args.dry_run else 'build-report.json')
    log_path = out / ('dry-run.log' if args.dry_run else 'build.log')
    logf = open(log_path, 'a', encoding='utf-8')
    def log(message):
        line = time.strftime('%H:%M:%S ') + message
        print(line, flush=True); logf.write(line + '\n'); logf.flush()
    version = program_version()
    log(f'DeepSteam {version}: scanning {ROOT}')
    files, links, excluded, suspicious, frontend = scan()
    total = sum(size for _, _, size in files)
    report = {'version': version, 'root': str(ROOT), 'active_frontend': frontend, 'files': len(files),
              'bytes': total, 'gb': round(total / 1024**3, 2), 'junctions': len(links), 'excluded': excluded,
              'suspicious_names_for_review': suspicious[:200], 'by_folder': summarize(files)}
    log(f'{len(files)} files, {report["gb"]} GB, {len(links)} junctions, suspicious {len(suspicious)}')
    if args.dry_run:
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf-8'); log('dry run written'); logf.close(); return 0
    stem = f'DeepSteam-Setup-{version}-x64'
    exe, payload, archive = out / (stem + '.exe'), out / (stem + '.payload.dat'), out / (stem + '.zip.building')
    for existing in (exe, payload, archive):
        if existing.exists():
            raise RuntimeError('Output already exists; choose a new --out folder: ' + str(existing))
    log('compiling installer EXE'); compile_exe(exe)
    with tempfile.TemporaryDirectory(prefix='deepsteam-bootstrap-') as scratch:
        copy = Path(scratch) / 'DeepSteam.exe'
        shutil.copyfile(exe, copy)
        sign_file(args.signer, copy, log)
        bootstrap = copy.read_bytes()
    log('packing payload'); rows = build_zip(files, links, version, archive, log, source_binding)
    zip_bytes = archive.stat().st_size; zip_sha = sha256_of(archive)
    exe_bytes = exe.stat().st_size
    if exe_bytes + len(bootstrap) + 64 + zip_bytes + 64 <= MAX_PE_BYTES:
        append_payload(exe, bootstrap, archive, zip_bytes, zip_sha)
        archive.unlink(); container = 'embedded in EXE'
    else:
        # The EXE stays a small program; installed copies are this same (signed) file.
        exe.write_bytes(bootstrap)
        with open(archive, 'ab') as output:
            output.write(struct.pack('<16sQQ32s', TRAILER_MAGIC, 0, zip_bytes, bytes.fromhex(zip_sha)))
        archive.rename(payload); container = 'EXE + payload.dat (keep both files in one folder)'
    if container == 'embedded in EXE':
        sign_file(args.signer, exe, log)
    log('payload ' + container + f', {round(zip_bytes / 1024**3, 2)} GB compressed')
    self_test = out / 'self-test.txt'
    result = subprocess.run([str(exe), '--self-test', str(self_test)], timeout=3600)
    test_text = self_test.read_text('utf-8', errors='replace').strip() if self_test.exists() else '(no report)'
    log('self-test: ' + test_text)
    passed = result.returncode == 0 and test_text.startswith('PASS') and release_gate.source_identity(args.source_root) == source
    report.update(release_status='UNRELEASED_CANDIDATE', source_binding=source_binding,
                  container=container, compressed_bytes=zip_bytes, payload_sha256=zip_sha, exe=str(exe),
                  signed=bool(args.signer),
                  exe_sha256=sha256_of(exe), self_test=test_text, self_test_exit=result.returncode)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf-8')
    log('CANDIDATE ' + ('BUILT; NOT RELEASED' if passed else 'FAILED'))
    logf.close()
    if passed:
        artifacts = [exe] + ([payload] if payload.exists() else [])
        release_gate.begin(args.source_root, artifacts, out/'acceptance', version)
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
