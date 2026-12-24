"""Run the DeepSteam test suites against the portable Windows runtime (CI only).

The runtime is staged into the checkout (``runtime/python``) by ``windows_build.py python``,
which is the same layout an installation has, so the tests import exactly the modules a
learner's copy would load. Each test file runs in its own process: the suites are written to
be run one file at a time (``runtime/python/python.exe -B tests/<file>.py``), and one file's
module state must never decide another file's result.

Subcommands:
  pytest   --cache C --python P          install the pinned test runner into the runtime
  run      --python P --out O [paths]    run every Python test file, write JUnit + summary.json
  node     --python P --node N --out O   the same for the tests of the Host, its tools and the desktop shell
"""
from __future__ import annotations

import argparse
import json
import re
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
TEST_PINS = [('iniconfig', '2.3.0'), ('pluggy', '1.6.0'), ('pytest', '9.1.1'), ('pytest-asyncio', '1.5.0')]
DEFAULT_ROOTS = ['tests', 'installer', 'scripts', 'integration', 'desktop', 'reports', 'upstream/DeepTutor/deeptutor']
SKIP_DIRS = {'node_modules', '__pycache__', 'upstream', 'runtime', '.git'}
# These read one early compiled page by the hashed names of its files, which no later build has.
FIRST_PAGE_TESTS = {'tests/' + name + '.test.cjs' for name in (
    'background-jobs', 'bilibili-controls', 'chat-controls', 'companion-chat-consent', 'management-page',
    'reading-refresh', 'workspace-background-permission', 'workspace-interactions')}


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


def python_test(name: str) -> bool:
    return name.startswith('test_') and name.endswith('.py')


def node_test(name: str) -> bool:
    return name.endswith(('.test.mjs', '.test.cjs'))


def discover(roots: list[str], wanted=python_test) -> list[Path]:
    found = []
    for root in roots:
        base = SOURCE / root
        if base.is_file():
            found.append(base)
            continue
        for directory, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for name in sorted(files):
                if wanted(name):
                    found.append(Path(directory) / name)
    return found


def junit_counts(path: Path) -> dict:
    counts = {'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0, 'failed': []}
    if not path.is_file():
        return counts
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        # Node's junit reporter copies a test's output into the report as it is, and an escape
        # code from a colored log makes the XML unreadable. Drop the characters XML forbids.
        text = path.read_text('utf-8', errors='replace')
        text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', text)
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            # Still unreadable: count the file as one error so it is never read as a pass.
            counts.update(errors=1, failed=[f'{path.name}: unreadable junit report'])
            return counts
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
    python = Path(args.python)
    env = dict(os.environ)
    env.update(PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', DEEPSTEAM_TEST_PYTHON=str(python))
    if args.node:
        env = wb.node_env(Path(args.node), env)
    run_files(args, discover(args.paths or DEFAULT_ROOTS), env, 'Python tests (portable Windows runtime)',
              lambda rel, report: [str(python), '-B', '-m', 'pytest', rel, '-q', '-rfE', '-p', 'no:cacheprovider',
                                   f'--junitxml={report}', '-o', 'junit_family=xunit2'])


def cmd_node(args) -> None:
    # The document reader accepts paths inside the installation only, so the work folder lies there.
    python, node, work = Path(args.python).resolve(), Path(args.node), SOURCE / 'runtime' / 'host-tests'
    work.mkdir(parents=True, exist_ok=True)
    env = wb.node_env(node)
    env.update(PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', DEEPSTEAM_HARNESS_TEST_PYTHON=str(python),
               DEEPSTEAM_HARNESS_TEST_ROOT=str(work))
    if args.browser:
        env['DEEPSTEAM_TEST_CHROMIUM'] = args.browser
    files = [path for path in discover(args.paths or DEFAULT_ROOTS, node_test)
             if path.relative_to(SOURCE).as_posix() not in FIRST_PAGE_TESTS]
    run_files(args, files, env, 'Host, tool and desktop shell tests (portable Windows runtime)',
              lambda rel, report: [str(node), '--test', '--test-reporter=spec', '--test-reporter-destination=stdout',
                                   '--test-reporter=junit', f'--test-reporter-destination={report}', rel])


def run_files(args, files: list[Path], env: dict, title: str, command) -> None:
    """Run each file with ``command(file, report)`` in its own process."""
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for path in files:
        rel = path.relative_to(SOURCE).as_posix()
        report = out / (rel.replace('/', '__') + '.xml')
        started = time.monotonic()
        try:
            result = subprocess.run(command(rel, report), cwd=SOURCE, env=env, capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=args.timeout)
            code, output = result.returncode, result.stdout + result.stderr
        except subprocess.TimeoutExpired as exc:
            code, output = 'timeout', f'timed out after {args.timeout}s\n' + str(exc.stdout or '')
        seconds = round(time.monotonic() - started, 1)
        counts = junit_counts(report)
        # 5 = pytest collected no tests; that is not a failure of the file.
        status = 'pass' if code in (0, 5) else 'fail'
        rows.append({'file': rel, 'status': status, 'exit': code, 'seconds': seconds, **counts})
        (out / (rel.replace('/', '__') + '.log')).write_text(output, 'utf-8')
        wb.log(f'{status.upper():4} {rel} exit={code} tests={counts["tests"]} '
               f'fail={counts["failures"]} err={counts["errors"]} skip={counts["skipped"]} {seconds}s')
        if args.paths:  # Files named by hand: their whole output, passed or not.
            print(output[-200_000:], flush=True)
        elif status == 'fail':
            print(output[-6000:], flush=True)
    totals = {key: sum(row[key] for row in rows) for key in ('tests', 'failures', 'errors', 'skipped')}
    failing = [row['file'] for row in rows if row['status'] == 'fail']
    summary = {'files': len(rows), 'failing_files': failing, **totals, 'rows': rows}
    (out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), 'utf-8')
    lines = ['## ' + title, '',
             f"{len(rows)} files, {totals['tests']} tests, {totals['failures']} failures, "
             f"{totals['errors']} errors, {totals['skipped']} skipped", '']
    if failing:
        lines += ['| file | exit | failed tests |', '| --- | --- | --- |']
        lines += [f"| {row['file']} | {row['exit']} | {len(row['failed'])} |" for row in rows if row['status'] == 'fail']
    idle = [row['file'] for row in rows if row['tests'] and row['tests'] == row['skipped']]
    if idle:  # A file that skips everything checks nothing, so say it instead of counting it as passed.
        lines += ['', 'Skipped as a whole: ' + ', '.join(idle)]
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
    p = sub.add_parser('node'); p.add_argument('--python', required=True); p.add_argument('--node', required=True)
    p.add_argument('--out', required=True); p.add_argument('--browser')
    p.add_argument('--timeout', type=int, default=1800)
    p.add_argument('--report-only', action='store_true'); p.add_argument('paths', nargs='*')
    args = parser.parse_args()
    {'pytest': cmd_pytest, 'run': cmd_run, 'node': cmd_node}[args.command](args)


if __name__ == '__main__':
    main()
