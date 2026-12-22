"""Download the installer that a workflow run built, and check that it arrived whole.

actions/download-artifact has reported success for a download that broke off (job 157578258811
got an installer without its end), and the failure then looked like a fault of the installer.
GitHub records the SHA-256 of every artifact, so this script compares it, tries again, and fails
here when the download stays broken. Every job that uses the installer gets it through this script.

    python .github/ci/installer_artifact.py --run <run id> --out <folder>

Needs GH_TOKEN (read access to Actions) and GITHUB_REPOSITORY. Standard library and gh only.
"""
from pathlib import Path
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import zipfile

ARTIFACT = 'DeepSteam-installer'
ATTEMPTS = 3


def gh(path: str, **options) -> subprocess.CompletedProcess:
    return subprocess.run(['gh', 'api', f'repos/{os.environ["GITHUB_REPOSITORY"]}/{path}'], **options)


def find(run: str) -> dict:
    listed = gh(f'actions/runs/{run}/artifacts?name={ARTIFACT}', check=True, stdout=subprocess.PIPE).stdout
    # A repeated build adds another artifact of the same name; the newest is the one that counts.
    artifacts = sorted((item for item in json.loads(listed)['artifacts'] if not item['expired']), key=lambda item: item['id'])
    if not artifacts:
        raise SystemExit(f'Run {run} has no installer (they are kept for 7 days)')
    return artifacts[-1]


def fetch(artifact: dict, archive: Path) -> None:
    with open(archive, 'wb') as output:
        gh(f'actions/artifacts/{artifact["id"]}/zip', stdout=output)


def download(run: str, out: Path, *, find=find, fetch=fetch, pause: float = 10) -> list[Path]:
    artifact = find(run)
    expected = artifact.get('digest') or ''
    if not expected.startswith('sha256:'):
        raise SystemExit(f'GitHub recorded no SHA-256 for the installer of run {run}')
    out.mkdir(parents=True, exist_ok=True)
    archive = out / 'installer-artifact.zip'
    try:
        for attempt in range(1, ATTEMPTS + 1):
            fetch(artifact, archive)
            with open(archive, 'rb') as stream:
                actual = 'sha256:' + hashlib.file_digest(stream, 'sha256').hexdigest()
            print(f'Attempt {attempt}: {archive.stat().st_size:,} bytes, {actual}', flush=True)
            if actual == expected:
                break
            print(f'  incomplete or damaged; GitHub recorded {artifact["size_in_bytes"]:,} bytes, {expected}', flush=True)
            if attempt < ATTEMPTS:
                time.sleep(pause)
        else:
            raise SystemExit(f'The installer of run {run} could not be downloaded whole in {ATTEMPTS} attempts')
        with zipfile.ZipFile(archive) as package:
            package.extractall(out)
            return [out / name for name in package.namelist()]
    finally:
        archive.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--run', required=True)
    parser.add_argument('--out', type=Path, required=True)
    options = parser.parse_args()
    for file in download(options.run, options.out):
        print(f'{file} {file.stat().st_size:,} bytes')
    return 0


if __name__ == '__main__':
    sys.exit(main())
