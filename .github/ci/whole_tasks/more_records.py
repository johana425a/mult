"""More learner data for the move, as somebody has who used the older version for months (temporary).

    python more_records.py seed <old state root> <list.json>
    python more_records.py check <old state root> <new state root> <list.json>
"""
import hashlib, json, os, random, sqlite3, stat, subprocess, sys
from pathlib import Path

what, old = sys.argv[1], Path(sys.argv[2])
sys.stdout.reconfigure(encoding='utf-8', errors='replace')


def long(path):
    return Path('\\\\?\\' + str(path)) if os.name == 'nt' and not str(path).startswith('\\\\?\\') else Path(path)


def digest(path):
    with open(long(path), 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


WAL = r"""
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute('PRAGMA journal_mode=WAL')
db.execute('PRAGMA wal_autocheckpoint=0')
db.execute('CREATE TABLE IF NOT EXISTS pages (id INTEGER PRIMARY KEY, path TEXT, body TEXT)')
db.executemany('INSERT INTO pages(path, body) VALUES (?, ?)', [(sys.argv[2], 'x' * 2000)] * 300)
db.commit()
os._exit(0)
"""

if what == 'seed':
    random.seed(7)
    files, databases = {}, []
    user = Path('data/deeptutor/.deeptutor/data/user/workspace')

    def put(relative, data):
        target = long(old / relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        files[str(relative).replace('\\', '/')] = hashlib.sha256(data).hexdigest()
        return target

    for chapter in range(20):
        for note in range(30):
            put(Path(f'data/deeptutor/资料/第 {chapter} 章 细胞膜/笔记 {note}.md'), f'# 笔记 {chapter}.{note}\n'.encode() * random.randint(1, 400))
    for book in range(12):
        for page in range(25):
            put(user / f'books/book_{book}/pages/page_{page}.json', json.dumps({'title': f'第 {page} 页', 'text': '膜蛋白 ' * random.randint(5, 900)}, ensure_ascii=False).encode())
    for number in range(120):
        put(Path(f'data/deeptutor/.deeptutor/data/knowledge_bases/细胞生物学/raw/讲义 {number}.pdf'), b'%PDF-1.4 ' + random.randbytes(random.randint(20_000, 400_000)))
    for number in range(40):
        put(Path(f'data/openmaic/classrooms/lesson_{number}.json'), json.dumps({'id': number, 'title': '课堂'}, ensure_ascii=False).encode())
        put(Path(f'data/uploads/照片 {number}.png'), random.randbytes(30_000))
    put(user / 'videos/lecture.mp4', random.randbytes(80_000_000))
    put(user / ('研究报告/' + '很长的文件夹名字' * 9 + '/' + '很长的文件夹名字' * 9 + '/报告.md'), '# 报告\n'.encode())
    os.chmod(put(user / 'marked/只读.md', b'read only'), stat.S_IREAD)
    for name in ('data/deeptutor/.deeptutor/data/knowledge_bases/细胞生物学/index.sqlite3', str(user / 'learning/pages.sqlite3'), 'runtime/deeptutor-home/data/user/more.sqlite3'):
        target = old / name
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([sys.executable, '-I', '-c', WAL, str(target), str(old / 'data/deeptutor/资料')], check=True)
        databases.append(name.replace('\\', '/'))
    Path(sys.argv[3]).write_text(json.dumps({'files': files, 'databases': databases}, ensure_ascii=False), encoding='utf-8')
    print(len(files), 'more files,', len(databases), 'databases with a log')
else:
    new, listed = Path(sys.argv[3]), json.loads(Path(sys.argv[4]).read_text(encoding='utf-8'))
    missing = [name for name in listed['files'] if not long(new / name).is_file()]
    other = [name for name, sha in listed['files'].items() if name not in missing and digest(new / name) != sha]
    print(f"{len(listed['files'])} files: {len(missing)} missing, {len(other)} with another content", missing[:5], other[:5])
    bad = len(missing) + len(other)
    for name in listed['databases']:
        try:
            db = sqlite3.connect(new / name)
            rows, paths = db.execute('SELECT count(*), group_concat(DISTINCT path) FROM pages').fetchone()
            db.close()
        except sqlite3.Error as error:
            rows, paths = 0, repr(error)
        print(f'  {name}: {rows} of 300 rows, {paths}')
        bad += rows != 300 or str(old) + os.sep in str(paths) + os.sep and str(old) != str(new)
    left = new / 'data/.previous-install'
    print('  left in the work folder:', sorted(os.listdir(left)) if left.is_dir() else None)
    raise SystemExit(1 if bad else 0)
