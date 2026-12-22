"""Run the DeepSteam Python test suites against the portable Windows runtime (CI only).

The runtime is staged into the checkout (``runtime/python``) by ``windows_build.py python``,
which is the same layout an installation has, so the tests import exactly the modules a
learner's copy would load. Each test file runs in its own process: the suites are written to
be run one file at a time (``runtime/python/python.exe -B tests/<file>.py``), and one file's
module state must never decide another file's result.

Subcommands:
  pytest   --cache C --python P          install the pinned test runner into the runtime
  run      --python P --out O [paths]    run every test file, write JUnit + summary.json
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
import windows_build as wb  # noqa: E402

SOURCE = wb.SOURCE
# Test-only packages. packaging, Pygments and colorama come from the runtime freeze.
TEST_PINS = [('iniconfig', '2.3.0'), ('pluggy', '1.6.0'), ('pytest', '9.1.1')]
DEFAULT_ROOTS = ['tests', 'installer', 'scripts', 'integration', 'desktop', 'reports']
SKIP_DIRS = {'node_modules', '__pycache__', 'upstream', 'runtime', '.git'}


def cmd_pytest(args) -> None:
    cache, python = Path(args.cache), Path(args.python)
    wheels = []
    for name, version in TEST_PINS:
        url, digest, filename = wb.pypi_wheel(name, version)
        wb.log(f'test pin {name}=={version}: {filename} sha256 {digest}')
        wheels.append(wb.fetch(url, digest, cache / 'wheels', filename))
    wb.run([python, '-I', '-m', 'pip', 'install', '--no-index', '--no-deps', '--no-compile',
            '--no-warn-script-location', '--disable-pip-version-check', '--no-cache-dir', *wheels])
    wb.run([python, '-I', '-B', '-c', 'import pytest; print("pytest", pytest.__version__)'])


def discover(roots: list[str]) -> list[Path]:
    found = []
    for root in roots:
        base = SOURCE / root
        if base.is_file():
            found.append(base)
            continue
        for directory, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for name in sorted(files):
                if name.startswith('test_') and name.endswith('.py'):
                    found.append(Path(directory) / name)
    return found


def junit_counts(path: Path) -> dict:
    counts = {'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0, 'failed': []}
    if not path.is_file():
        return counts
    root = ET.parse(path).getroot()
    for case in root.iter('testcase'):
        counts['tests'] += 1
        name = f"{case.get('classname', '')}::{case.get('name', '')}"
        if case.find('failure') is not None:
            counts['failures'] += 1
            counts['failed'].append(name)
        elif case.find('error') is not None:
            counts['errors'] += 1
            counts['failed'].append(name)
        elif case.find('skipped') is not None:
            counts['skipped'] += 1
    return counts


def cmd_run(args) -> None:
    python, out = Path(args.python), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    files = discover(args.paths or DEFAULT_ROOTS)
    env = dict(os.environ)
    env.update(PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', DEEPSTEAM_TEST_PYTHON=str(python))
    if args.node:
        env = wb.node_env(Path(args.node), env)
    rows = []
    for path in files:
        rel = path.relative_to(SOURCE).as_posix()
        report = out / (rel.replace('/', '__') + '.xml')
        started = time.monotonic()
        command = [str(python), '-B', '-m', 'pytest', rel, '-q', '-rfE', '-p', 'no:cacheprovider',
                   f'--junitxml={report}', '-o', 'junit_family=xunit2']
        try:
            result = subprocess.run(command, cwd=SOURCE, env=env, capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=args.timeout)
            code, output = result.returncode, result.stdout + result.stderr
        except subprocess.TimeoutExpired as exc:
            code, output = 'timeout', f'timed out after {args.timeout}s\n' + str(exc.stdout or '')
        seconds = round(time.monotonic() - started, 1)
        counts = junit_counts(report)
        # 5 = no tests collected; that is not a failure of the file.
        status = 'pass' if code in (0, 5) else 'fail'
        rows.append({'file': rel, 'status': status, 'exit': code, 'seconds': seconds, **counts})
        (out / (rel.replace('/', '__') + '.log')).write_text(output, 'utf-8')
        wb.log(f'{status.upper():4} {rel} exit={code} tests={counts["tests"]} '
               f'fail={counts["failures"]} err={counts["errors"]} skip={counts["skipped"]} {seconds}s')
        if status == 'fail':
            print(output[-6000:], flush=True)
    totals = {key: sum(row[key] for row in rows) for key in ('tests', 'failures', 'errors', 'skipped')}
    failing = [row['file'] for row in rows if row['status'] == 'fail']
    summary = {'files': len(rows), 'failing_files': failing, **totals, 'rows': rows}
    (out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), 'utf-8')
    lines = ['## Python tests (portable Windows runtime)', '',
             f"{len(rows)} files, {totals['tests']} tests, {totals['failures']} failures, "
             f"{totals['errors']} errors, {totals['skipped']} skipped", '']
    if failing:
        lines += ['| file | exit | failed tests |', '| --- | --- | --- |']
        lines += [f"| {row['file']} | {row['exit']} | {len(row['failed'])} |" for row in rows if row['status'] == 'fail']
    step_summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if step_summary:
        with open(step_summary, 'a', encoding='utf-8') as stream:
            stream.write('\n'.join(lines) + '\n')
    print('\n'.join(lines), flush=True)
    if failing and not args.report_only:
        raise SystemExit(f'{len(failing)} test file(s) failed')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('pytest'); p.add_argument('--cache', required=True); p.add_argument('--python', required=True)
    p = sub.add_parser('run'); p.add_argument('--python', required=True); p.add_argument('--out', required=True)
    p.add_argument('--node'); p.add_argument('--timeout', type=int, default=900)
    p.add_argument('--report-only', action='store_true'); p.add_argument('paths', nargs='*')
    args = parser.parse_args()
    {'pytest': cmd_pytest, 'run': cmd_run}[args.command](args)


if __name__ == '__main__':
    main()
