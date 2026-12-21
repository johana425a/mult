"""利用者の設定を読み込まずに公開ソースを検証する。"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
KANA = re.compile(r'[\u3041-\u3096\u30a1-\u30fa]')
PRIVATE_PARTS = {'node_modules', '.git', '.next', '.next-github', '__pycache__', '.pytest_cache',
                 '.venv', 'browser-profile', 'userData', 'harness-state', '.cache', '.turbo'}
PRIVATE_SUFFIXES = {'.log', '.db', '.sqlite', '.sqlite3', '.pem', '.key', '.pfx', '.p12', '.pyc', '.pyo'}
PRIVATE_CONTENT = {
    'private_key': re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----'),
    'api_credential': re.compile(rb'\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}\b|\bgh[pousr]_[A-Za-z0-9]{30,}\b'),
    'developer_runtime_path': re.compile(rb'(?i)[DE]:(?:\\+|/)(?:DeepSteam-(?:RunCache|Data|GitHub-r[0-9]+|Public-English)|EduAgent-Contest)(?:\\+|/|\b)'),
}

def main() -> int:
    content = (ROOT / 'PUBLIC-SOURCE-MANIFEST.json').read_bytes()
    manifest = json.loads(content)
    failures = []
    if manifest.get('documentation_language') != 'ja':
        failures.append({'file': 'PUBLIC-SOURCE-MANIFEST.json', 'reason': '公開文書の言語設定が一致しません。'})
    for name in ('LOCAL-BUILD-INFO.json', 'PACKAGE-MANIFEST.json'):
        package = json.loads((ROOT / name).read_text('utf-8'))
        if (package.get('source_manifest_sha256') != hashlib.sha256(content).hexdigest()
                or package.get('version') != manifest.get('version')
                or package.get('source_files_hashed', manifest['file_count']) != manifest['file_count']):
            failures.append({'file': name, 'reason': '公開ファイル一覧と配布情報が一致しません。'})
    if manifest.get('default_interface_language') != 'en':
        failures.append({'file': 'PUBLIC-SOURCE-MANIFEST.json', 'reason': 'アプリの既定言語の設定が一致しません。'})
    rows = manifest['files']
    paths = [row['path'] for row in rows]
    if len(set(paths)) != len(paths) or manifest.get('file_count') != len(rows):
        failures.append({'file': 'PUBLIC-SOURCE-MANIFEST.json', 'reason': 'ファイル名の重複または件数の不一致があります。'})
    for row in rows:
        relative = Path(row['path'])
        if relative.is_absolute() or '..' in relative.parts or not row['path'].isascii() or ':' in row['path'] or '\\' in row['path']:
            failures.append({'file': row['path'], 'reason': '使用できないファイル名です。'})
            continue
        if PRIVATE_PARTS.intersection(relative.parts) or relative.suffix.lower() in PRIVATE_SUFFIXES or relative.parts[0] in {'data', 'runtime', 'cache'} or relative.name.startswith('.env'):
            failures.append({'file': row['path'], 'reason': '非公開の状態、認証情報、実行環境の生成物は除外してください。'})
            continue
        target = ROOT / relative
        if target.is_symlink() or target.is_junction() or not target.is_file():
            failures.append({'file': row['path'], 'reason': 'ファイルが存在しないか、リンクが含まれています。'})
            continue
        target.resolve().relative_to(ROOT)
        data = target.read_bytes()
        for reason, pattern in PRIVATE_CONTENT.items():
            if pattern.search(data):
                failures.append({'file': row['path'], 'reason': reason})
        if row.get('checkout_eol') is not None:
            if row['checkout_eol'] != 'crlf' or relative.suffix.lower() != '.cmd':
                failures.append({'file': row['path'], 'reason': '未対応の改行変換です。'})
                continue
            # 上流の指定で CRLF になるコマンドファイルを Git の保存形式にそろえる。
            data = data.replace(b'\r\n', b'\n')
        if len(data) != row['bytes'] or hashlib.sha256(data).hexdigest() != row['sha256']:
            failures.append({'file': row['path'], 'reason': 'ファイルの内容が一覧と一致しません。'})
        blob_sha = hashlib.sha1(b'blob ' + str(len(data)).encode('ascii') + b'\0' + data).hexdigest()
        if blob_sha != row['git_blob_sha']:
            failures.append({'file': row['path'], 'reason': 'Git オブジェクトの識別子が一致しません。'})
        try:
            text = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            if relative.suffix.lower() == '.md' and relative.parts[0] not in {'upstream', 'licenses'}:
                failures.append({'file': row['path'], 'reason': '文書を UTF-8 で読み込めません。'})
            continue
        if (relative.suffix.lower() == '.md' and relative.parts[0] not in {'upstream', 'licenses'}
                and not KANA.search(text)):
            failures.append({'file': row['path'], 'reason': '公開文書の日本語表記を確認してください。'})
    defaults = {
        'upstream/DeepTutor/deeptutor/services/settings/interface_settings.py': ('os.environ.get("DEEPSTEAM_DEFAULT_LANGUAGE") == "zh" else "en"',),
        'upstream/DeepTutor/web/i18n/languages.ts': ('process.env.NEXT_PUBLIC_DEEPSTEAM_DEFAULT_LANGUAGE === "zh" ? "zh" : "en"',),
        'upstream/DeepTutor/web/context/AppShellContext.tsx': ('useState<AppLanguage>(DEFAULT_APP_LANGUAGE)',),
        'upstream/OpenMAIC/lib/i18n/types.ts': ("process.env.NEXT_PUBLIC_DEEPSTEAM_DEFAULT_LANGUAGE === 'zh' ? 'zh-CN' : 'en-US'",),
    }
    for name, expected in defaults.items():
        if not (ROOT / name).is_file() or not all(item in (ROOT / name).read_text('utf-8') for item in expected):
            failures.append({'file': name, 'reason': 'アプリの既定言語を確認できません。'})
    print(json.dumps({'checked_files': len(rows), 'failures': failures,
                      'default_language': 'en', 'localized_source_and_upstream_notices_preserved': True,
                      'user_configuration_read': False, 'network_calls': 0}, indent=2, ensure_ascii=False))
    return 1 if failures else 0

if __name__ == '__main__':
    raise SystemExit(main())
