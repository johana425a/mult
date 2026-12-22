"""Record which installed files DeepSteam opens while the smoke test uses it.

    python -I -B payload_trace.py mark   --app <install root>
    python -I -B payload_trace.py report --app <install root> --out <list.txt>

`mark` sets the access time of every payload file to a fixed day in the past and keeps its
modification time. `report` counts the files read since then and fails when one of them is
named by installer/unused_payload.py. Source maps are counted apart: loaders read one when it
is there, only to name the original line in an error, and go on without it. A build made with those rules no longer contains such
files, so the comparison says most when it runs on an installer made before a new rule
(`reuse_run`). A file that was not opened is only a candidate: another feature may use it.
"""
import argparse
from collections import Counter
import importlib.util
import json
import os
from pathlib import Path
import sys

PAST = 978_307_200   # 2001-01-01; NTFS only updates access times that are over an hour old
RULES = Path(__file__).resolve().parents[2] / 'installer' / 'unused_payload.py'
CONTROLS = ('runtime/python/python313.dll', 'scripts/portal_runtime.py')   # every start uses these


def payload(app):
    rows = json.loads((app / 'installer/payload-manifest.json').read_text('utf-8-sig'))['files']
    return [row['path'].replace('\\', '/') for row in rows]


def native(app, name):
    value = str(app / name)
    return '\\\\?\\' + value.replace('/', '\\') if os.name == 'nt' else value


def mark(app):
    names = payload(app)
    for name in names:
        path = native(app, name)
        os.utime(path, ns=(PAST * 10 ** 9, os.stat(path).st_mtime_ns))
    print(f'marked {len(names)} files')


def report(app, out):
    spec = importlib.util.spec_from_file_location('unused_payload', RULES)
    rules = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rules)
    names = payload(app)
    opened = {name for name in names if os.path.exists(native(app, name))
              and os.stat(native(app, name)).st_atime > PAST + 86400}
    missing = [name for name in CONTROLS if name in names and name not in opened]
    if missing:
        raise SystemExit('Windows did not record access times for: ' + ', '.join(missing))
    area = lambda name: '/'.join(name.split('/')[:3 if name.startswith('runtime/') else 1])
    total, used = Counter(map(area, names)), Counter(map(area, opened))
    print(f'opened {len(opened)} of {len(names)} files')
    for name, count in total.most_common(25):
        print(f'  {used[name]:>6} of {count:>6}  {name}')
    named = rules.select(names)
    maps = sum(name.endswith('.map') for name in opened & named.keys())
    wrong = sorted(name for name in opened & named.keys() if not name.endswith('.map'))
    print(f'named by the removal rules: {len(named)} installed, {len(wrong)} opened, and {maps} source maps')
    for name in wrong[:40]:
        print(f'  OPENED {name}  ({named[name]})')
    Path(out).write_text('\n'.join(sorted(opened)) + '\n', 'utf-8')
    return 1 if wrong else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('mark', 'report'))
    parser.add_argument('--app', required=True)
    parser.add_argument('--out')
    args = parser.parse_args()
    app = Path(args.app).resolve(strict=True)
    sys.exit(mark(app) if args.action == 'mark' else report(app, args.out))


if __name__ == '__main__':
    main()
