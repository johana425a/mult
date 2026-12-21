"""ステージ済みのファイルから公開用の一覧を作成する。

作業ツリーの未登録ファイルを除外し、対象ファイルがステージ済みの
内容と一致している場合に限り、ハッシュ値を記録する。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED = {'PUBLIC-SOURCE-MANIFEST.json', 'PACKAGE-MANIFEST.json', 'LOCAL-BUILD-INFO.json'}
PRIVATE = {'node_modules', '.git', '.next', '.next-github', '__pycache__', '.pytest_cache',
           '.venv', 'browser-profile', 'userData', 'harness-state', '.cache', '.turbo', 'dist'}


def write(name: str, value: dict) -> None:
    text = json.dumps(value, indent=2, ensure_ascii=False) + '\n'
    (ROOT / name).write_text(text, encoding='utf-8', newline='\n')


def main() -> int:
    identity = json.loads((ROOT / 'RELEASE-IDENTITY.json').read_text('utf-8-sig'))
    raw = subprocess.check_output(['git', 'ls-files', '--stage', '-z'], cwd=ROOT)
    index = {}
    for entry in raw.decode('utf-8').split('\0'):
        if not entry:
            continue
        metadata, name = entry.split('\t', 1)
        mode, oid, stage = metadata.split()
        if stage != '0' or mode not in ('100644', '100755'):
            raise ValueError('未解決の変更または未対応のファイル形式です。対象ファイル ' + name)
        if name not in EXCLUDED:
            index[name] = oid
    names = sorted(index)
    attributes = subprocess.check_output(
        ['git', 'check-attr', '--cached', '-z', '--stdin', 'eol'],
        input=('\0'.join(names) + '\0').encode('utf-8'), cwd=ROOT,
    ).decode('utf-8').split('\0')
    checkout_eol = dict(zip(attributes[::3], attributes[2::3]))
    rows = []
    for name in names:
        path = Path(name)
        target = ROOT / path
        if path.parts[0] in {'runtime', 'data', 'cache'} or PRIVATE.intersection(path.parts):
            raise ValueError('生成物または非公開ファイルを検出しました。対象ファイル ' + name)
        if not name.isascii() or path.is_absolute() or '..' in path.parts or target.is_symlink() or target.is_junction():
            raise ValueError('公開できないパスです。対象ファイル ' + name)
        target.resolve().relative_to(ROOT)
        data = target.read_bytes()
        crlf = checkout_eol.get(name) == 'crlf'
        if crlf:
            if target.suffix.lower() != '.cmd':
                raise ValueError('想定外の改行指定です。対象ファイル ' + name)
            data = data.replace(b'\r\n', b'\n')
        oid = hashlib.sha1(b'blob ' + str(len(data)).encode('ascii') + b'\0' + data).hexdigest()
        if oid != index[name]:
            raise ValueError('ステージ済みの内容と一致しません。対象ファイル ' + name)
        row = {'path': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(), 'git_blob_sha': oid}
        if crlf:
            row['checkout_eol'] = 'crlf'
        rows.append(row)
    manifest = {
        'product': 'DeepSteam', 'edition': identity['edition'],
        'version': identity['version'], 'source_base_commit': identity['source_base_commit'],
        'default_interface_language': 'en', 'documentation_language': identity['documentation_language'],
        'timezone_policy': 'detect_at_runtime',
        'scope': '公開用のソース、ライセンス、テスト、検証記録を収録しています。依存関係の実体、個人のデータ、認証情報は含みません。',
        'manifest_files_excluded_from_own_hash_list': sorted(EXCLUDED),
        'file_count': len(rows), 'files': rows,
    }
    write('PUBLIC-SOURCE-MANIFEST.json', manifest)
    digest = hashlib.sha256((ROOT / 'PUBLIC-SOURCE-MANIFEST.json').read_bytes()).hexdigest()
    write('PACKAGE-MANIFEST.json', {
        'product': 'DeepSteam', 'edition': identity['edition'], 'version': identity['version'],
        'default_language': 'en', 'documentation_language': identity['documentation_language'], 'default_timezone': 'runtime_local',
        'scope': 'source_tests_notices_and_sanitized_records', 'file_manifest': 'PUBLIC-SOURCE-MANIFEST.json',
        'source_files_hashed': len(rows), 'source_manifest_sha256': digest,
        'runtime_binaries_included': False, 'model_weights_included': False,
        'user_data_included': False, 'credentials_included': False,
        'machine_configuration_included': False, 'installed_application_included': False,
        'new_binary_release': False,
    })
    write('LOCAL-BUILD-INFO.json', {
        'product': 'DeepSteam', 'version': identity['version'], 'edition': identity['edition'],
        'source_repository': identity['source_repository'], 'source_base_commit': identity['source_base_commit'],
        'source_manifest': 'PUBLIC-SOURCE-MANIFEST.json', 'source_manifest_sha256': digest,
        'paired_installed_version': identity['paired_installed_version'],
        'paired_openmaic_build': identity['paired_openmaic_build'],
        'default_interface_language': 'en', 'timezone_policy': 'runtime_local',
        'execution_core': 'official-harness', 'full_clean_installer_rebuild_verified': bool(identity.get('full_clean_installer_rebuild_verified')),
        'publication_scope': 'デスクトップ版のソースと関連資料を公開しています。インストーラーは含みません。',
        'documentation': ['docs/architecture.md', 'docs/validation.md', 'docs/project-status.md', 'docs/source-provenance.md'],
    })
    print(json.dumps({'files': len(rows), 'manifest_sha256': digest}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
