"""Put this branch's setup program and scripts into an installer that another run built.

    python rebuild.py <installer.exe> <new installer.exe>
"""
import hashlib, json, struct, sys, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'installer'))
import build_standalone_release as release

old, new = map(Path, sys.argv[1:3])
payload = new.with_suffix('.zip')
with open(old, 'rb') as source, open(payload, 'wb') as target:
    source.seek(-64, 2)
    magic, offset, size, _ = struct.unpack('<16sQQ32s', source.read(64))
    assert magic == release.TRAILER_MAGIC, magic
    source.seek(offset)
    while size:
        block = source.read(min(size, 8 << 20)); target.write(block); size -= len(block)
MANIFEST = 'installer/payload-manifest.json'
MADE_BY_THE_BUILD = {MANIFEST, 'installer/junctions.json', 'installer/uninstall-manifest.json'}
with zipfile.ZipFile(payload, 'a', zipfile.ZIP_DEFLATED, allowZip64=True) as package:
    names = set(package.namelist())
    manifest = json.loads(package.read(MANIFEST))
    rows = {row['path']: row for row in manifest['files']}
    changed = {}
    for file in [f for folder in ('scripts', 'portal', 'installer') for f in (ROOT / folder).rglob('*') if f.is_file()]:
        name, data = file.relative_to(ROOT).as_posix(), file.read_bytes().replace(b'\r\n', b'\n')
        if name in MADE_BY_THE_BUILD: continue
        if name in names and package.read(name).replace(b'\r\n', b'\n') != data or name == 'scripts/patient_files.cjs':
            changed[name] = data
    def put(name, data):
        for info in [info for info in package.filelist if info.filename == name]:
            package.filelist.remove(info); package.NameToInfo.pop(name, None)
        package.writestr(name, data)
    for name, data in changed.items():
        print('changed:', name, len(data), 'new' if name not in names else '')
        put(name, data)
        row = {'path': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
        if name in rows: rows[name].update(row)
        else: manifest['files'].append(row)
    put(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=1).encode())
release.compile_exe(new)
program = new.read_bytes()
release.append_payload(new, program, payload, payload.stat().st_size, release.sha256_of(payload))
payload.unlink()
print('rebuilt:', new, new.stat().st_size, 'bytes, program', len(program))
