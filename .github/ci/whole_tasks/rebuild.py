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
ASAR = 'runtime/desktop/resources/app.asar'


def window_program(archive):
    """app.asar with this branch's files of the window: new contents go to its end."""
    _, header_size, _, length = struct.unpack('<4I', archive[:16])
    header, body, changed = json.loads(archive[16:16 + length]), bytearray(archive[8 + header_size:]), []
    for name, row in header['files'].items():
        file = ROOT / 'desktop' / name
        data = file.read_bytes()
        if not name.endswith(('.png', '.ico')):
            data = data.replace(b'\r\n', b'\n')
        if bytes(body[int(row['offset']):int(row['offset']) + row['size']]).replace(b'\r\n', b'\n') == data.replace(b'\r\n', b'\n'):
            continue
        digest = hashlib.sha256(data).hexdigest()
        row.update(size=len(data), offset=str(len(body)), integrity={'algorithm': 'SHA256', 'hash': digest, 'blockSize': 4194304, 'blocks': [digest]})
        body += data
        changed.append(name)
    words = json.dumps(header, separators=(',', ':')).encode()
    padded = words + b'\0' * (-len(words) % 4)
    return struct.pack('<4I', 4, len(padded) + 8, len(padded) + 4, len(words)) + padded + bytes(body), changed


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
    asar, files = window_program(package.read(ASAR))
    print('window program, changed:', files)
    if files:
        changed[ASAR] = asar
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
