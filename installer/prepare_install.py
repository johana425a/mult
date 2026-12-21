"""Verify installed payload, rebuild contained junctions, and initialize new data."""
from __future__ import annotations
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import _winapi

sys.path.insert(0, str(Path(__file__).resolve().parent))
from repair_install_paths import repair
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from offline_tokenizer import configure_tokenizer_cache

ROOT = Path(sys.argv[1]).resolve()


def native(path: Path) -> str:
    value = str(path)
    return value if value.startswith('\\\\?\\') else '\\\\?\\' + value


def contained(value: str) -> Path:
    relative = Path(value)
    if relative.is_absolute() or '..' in relative.parts or ':' in value:
        raise ValueError('Unsafe installation path')
    return ROOT / relative


def worker_count(limit: int) -> int:
    """Concurrent check lanes, bounded by the processor count; one on small machines."""
    cpus = os.cpu_count() or 1
    return 1 if cpus <= 2 else min(limit, cpus)


RECEIPT = Path('runtime/temp/extract-verified.tsv')
RECEIPT_HEADER = 'DeepSteam extract receipt v1'
FILETIME_EPOCH = 116444736000000000  # 1601-01-01 to 1970-01-01 in 100 ns units


def digest(path: Path) -> str:
    with open(native(path), 'rb', buffering=0) as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def take_extract_receipt(manifest_sha: str) -> dict:
    """Read and remove the installer's receipt of files checked while extracted.

    DeepSteamSetup.cs hashes each file's decompressed bytes against this
    manifest before moving it into place, and lists only those files. The
    receipt is used once: it is deleted here whatever its contents.
    """
    path = ROOT / RECEIPT
    try:
        if not path.is_file() or path.is_symlink():
            return {}
        text = path.read_text('utf-8')
    except OSError:
        return {}
    finally:
        try:
            if path.is_file() and not path.is_symlink():
                path.unlink()
        except OSError:
            pass
    lines = text.split('\n')
    if lines[0] != f'{RECEIPT_HEADER}\t{manifest_sha}':
        return {}
    rows = {}
    for line in lines[1:]:
        if not line:
            continue
        try:
            name, size, written, sha = line.split('\t')
            rows[base64.b64decode(name, validate=True).decode('utf-8')] = (int(size), int(written), sha)
        except (ValueError, UnicodeDecodeError):
            return {}
    return rows


def unchanged_since_extraction(path: Path, row: dict, receipt: dict) -> bool:
    entry = receipt.get(row['path'])
    if entry is None or entry[0] != row['bytes'] or entry[2] != row['sha256']:
        return False
    try:
        status = os.stat(native(path), follow_symlinks=False)
    except OSError:
        return False
    written = status.st_mtime_ns // 100 + FILETIME_EPOCH
    return status.st_size == entry[0] and written == entry[1]


def verify_payload(files: list) -> dict:
    """Check every installed payload file against the manifest.

    A file is accepted without re-reading only when the installer hashed its
    bytes against this exact manifest while writing it, and its size and write
    time are unchanged since. Every other file (for example one kept from an
    interrupted earlier run) is read and hashed here, in manifest order.
    """
    manifest_path = ROOT / 'installer' / 'payload-manifest.json'
    with open(native(manifest_path), 'rb') as stream:
        manifest_sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    receipt = take_extract_receipt(manifest_sha)
    total = len(files)
    hashed = 0
    print(f'Integrity: 0/{total}', flush=True)
    for index, row in enumerate(files, 1):
        path = contained(row['path'])
        if not unchanged_since_extraction(path, row, receipt):
            hashed += 1
            if digest(path) != row['sha256']:
                raise RuntimeError('Package integrity check failed: ' + row['path'])
        if index % 1000 == 0 or index == total:
            print(f'Integrity: {index}/{total}', flush=True)
    return {'files_hashed_after_extraction': hashed, 'files_hashed_while_extracting': total - hashed}


class CheckRunner:
    """Run self-check commands; stop the remaining ones after any failure.

    Each command's own output is captured and written as one block, so lines
    from concurrently running checks never interleave with progress lines.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.active: set[subprocess.Popen] = set()
        self.failed = threading.Event()

    def run(self, command, *, cwd=None, timeout=None, creationflags=0) -> bytes:
        if self.failed.is_set():
            raise RuntimeError('Stopped after another installation check failed')
        process = subprocess.Popen([str(part) for part in command], cwd=cwd, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, creationflags=creationflags)
        with self.lock:
            self.active.add(process)
            if self.failed.is_set():
                process.kill()
        try:
            try:
                output, _ = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                output, _ = process.communicate()
                self.emit(output)
                raise
            self.emit(output)
            if process.returncode != 0:
                raise subprocess.CalledProcessError(process.returncode, process.args, output)
            return output
        finally:
            with self.lock:
                self.active.discard(process)

    def emit(self, output: bytes) -> None:
        if not output:
            return
        with self.lock:
            sys.stdout.flush()
            sys.stdout.buffer.write(output if output.endswith(b'\n') else output + b'\n')
            sys.stdout.buffer.flush()

    def stop_all(self) -> None:
        self.failed.set()
        with self.lock:
            for process in list(self.active):
                try:
                    process.kill()
                except OSError:
                    pass


def run_lanes(runner: CheckRunner, lanes) -> None:
    """Run independent check lanes; each lane's own steps stay in order."""
    workers = worker_count(len(lanes))
    if workers == 1:
        for lane in lanes:
            lane()
        return
    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        futures = [pool.submit(lane) for lane in lanes]
        done, _ = wait(futures, return_when=FIRST_EXCEPTION)
        # Report the check that failed first, not a lane stopped because of it.
        first = next((future.exception() for future in futures
                      if future in done and future.exception() is not None), None)
        if first is not None:
            runner.stop_all()
        wait(futures)
        if first is not None:
            raise first
    finally:
        pool.shutdown(wait=True)


def main():
    manifest = json.loads((ROOT / 'installer' / 'payload-manifest.json').read_text('utf-8'))
    files = manifest['files']
    integrity = verify_payload(files)
    # Bounded phase counts report completed checks, never an animated estimate.
    runner = CheckRunner()
    runtime_done = 0
    def step():
        nonlocal runtime_done
        # Same lock as captured check output, so progress lines stay whole.
        with runner.lock:
            runtime_done += 1
            print(f'Runtime: {runtime_done}/12', flush=True)
    print('Runtime: 0/12', flush=True)
    links_report = repair(ROOT)
    print(f'Local dependency links: {links_report["dependency_links"]}', flush=True)
    for name in ('data', 'logs', 'cache', 'runtime/temp', 'reports'):
        (ROOT / name).mkdir(parents=True, exist_ok=True)
    configure_tokenizer_cache(ROOT)
    step()
    node = ROOT / 'runtime' / 'node' / 'node.exe'
    result = {'desktop_harness': False, 'mineru_verified': False, 'document_verified': False}

    # The three lanes below use separate runtimes (Node, the document tool's
    # own Python, the application Python) and share no files they write, so
    # they run side by side. Steps inside a lane keep their original order.
    def node_lane():
        runner.run([node, '--version'])
        step()
        desktop = ROOT / 'runtime/desktop/DeepSteam Desktop.exe'
        harness = ROOT / 'runtime/harness/sidecar.mjs'
        desktop_harness = desktop.is_file() or harness.is_file()
        if desktop_harness:
            required = (desktop, harness, ROOT / 'runtime/desktop/resources/app/main.cjs',
                        ROOT / 'runtime/desktop/resources/app/preload.cjs',
                        ROOT / 'scripts/harness_runtime.py', ROOT / 'scripts/desktop_runtime.py',
                        ROOT / 'scripts/runtime_lifecycle.py', ROOT / 'scripts/portal_runtime.py',
                        ROOT / 'scripts/deeptutor_runtime.py', ROOT / 'scripts/openmaic_runtime.py',
                        ROOT / 'scripts/render_runtime.py')
            if not all(path.is_file() for path in required):
                raise RuntimeError('Desktop/Harness package is incomplete; no account login was attempted')
            node_version = runner.run([node, '--version']).decode('ascii', 'replace').strip()
            if int(node_version.lstrip('v').split('.')[0]) < 22:
                raise RuntimeError('The pinned Harness Host requires bundled Node 22 or newer')
            runner.run([node, '--check', harness], timeout=30)
            runner.run([node, '--check', ROOT / 'runtime/desktop/resources/app/main.cjs'], timeout=30)
            runner.run([node, '--check', ROOT / 'runtime/desktop/resources/app/preload.cjs'], timeout=30)
        result['desktop_harness'] = desktop_harness
        step()
        runner.run([node, '-e', 'require.resolve("next"); console.log("OpenMAIC dependencies OK")'],
                   cwd=ROOT / 'runtime/openmaic-standalone')
        runner.run([node, ROOT / 'installer/test_sharp_runtime.js', ROOT], timeout=30)
        runner.run([node, ROOT / 'installer/test_next_image_cache.js', ROOT], timeout=30)
        if not (ROOT / 'runtime/render-service/node_modules/tsx/dist/cli.mjs').is_file():
            raise RuntimeError('Video renderer dependency link is not readable')
        step()

    def document_tool_lane():
        # Connection setup must work before a user chooses any teaching model.
        # Document parsing has a separate, installation-owned offline runtime.
        # MinerU is optional. The worker script is ordinary program code in every
        # package; the runtime is required only when this payload shipped it.
        mineru_python = ROOT / 'runtime/mineru/python.exe'
        mineru_worker = ROOT / 'scripts/mineru_document_worker.py'
        mineru_shipped = any(row['path'] == 'runtime/mineru/python.exe' for row in files)
        if mineru_shipped or mineru_python.is_file():
            if not mineru_python.is_file() or not mineru_worker.is_file():
                raise RuntimeError('Local document tool runtime is incomplete; repair this installation.')
            runner.run([mineru_python, '-I', '-B', str(mineru_worker), '--health'],
                       timeout=90, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            result['mineru_verified'] = True
        step()

    def application_lane():
        runner.run([sys.executable, '-I', '-B', '-c', 'import deeptutor, fastapi, uvicorn, psutil, PIL, pymupdf, faiss; print("Python application dependencies OK")'])
        step()
        runner.run([sys.executable, '-I', '-B', ROOT / 'installer/native_backend_probe.py'], timeout=45)
        step()
        runner.run([sys.executable, '-I', '-B', ROOT / 'scripts/verify_timezone_runtime.py'])
        step()
        # Test the shipped parser/OCR closure on the recipient's machine as well as
        # at build time. No workspace, account or language model is involved.
        document_reader = ROOT / 'scripts/workspace_document_reader.py'
        if document_reader.is_file():
            document_probe = ROOT / 'scripts/check_document_runtime.py'
            if not document_probe.is_file():
                raise RuntimeError('Document runtime self-check is missing; obtain the complete current installer.')
            runner.run([sys.executable, '-I', '-B', document_probe], timeout=150)
            result['document_verified'] = True
        step()
        runner.run([sys.executable, '-I', '-B', ROOT / 'installer/test_offline_tokenizer.py', ROOT])
        step()

    run_lanes(runner, (document_tool_lane, application_lane, node_lane))
    # Initialization writes the new installation's data; it runs only after
    # every check above has passed.
    runner.run([sys.executable, '-I', '-B', ROOT / 'scripts' / 'initialize_deepsteam.py'], cwd=ROOT)
    step()
    desktop_harness = result['desktop_harness']
    mineru_verified = result['mineru_verified']
    document_verified = result['document_verified']
    report = {'files_verified': len(files), **integrity, 'junctions_created_or_verified': links_report['dependency_links'],
              'standalone_install': True, 'network_required_for_install': False,
              'bundled_local_model': False, 'mineru_document_tool_verified': mineru_verified,
              'offline_tokenizer_verified_without_network': True,
              'packaged_timezone_database_verified': True,
              'packaged_document_imports_offline_ocr_and_source_images_verified': document_verified,
              'sharp_native_dll_and_exact_pixel_test_passed': True,
              'next_image_cache_separate_mode_no_disk_io_test_passed': True,
              'desktop_harness_program_entries_verified': desktop_harness,
              'desktop_harness_accounts_or_cloud_calls_tested': False,
              'models_called': False, 'source_machine_credentials_copied': False}
    (ROOT / 'reports' / 'installed-runtime-check.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    step()
    print('Installed package verification passed.', flush=True)


if __name__ == '__main__':
    main()
