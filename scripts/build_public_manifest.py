"""従来のコマンドからも共通の公開ファイル一覧を生成する。"""
from pathlib import Path
import runpy


if __name__ == '__main__':
    runpy.run_path(str(Path(__file__).with_name('update_public_source_manifest.py')), run_name='__main__')
