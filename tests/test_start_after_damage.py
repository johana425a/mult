"""The app opens although small files of its own were cut off or overwritten (ADR 0025)."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

HERE = Path(__file__).resolve().parent
SETTINGS = "runtime/deeptutor-home/data/user/settings/"
MARKER = "runtime/deeptutor-home/.deepsteam-defaults-v1.json"
START = """
import json, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1]]
from harness_direct_models_smoke import settle
_, workspace = settle(Path(sys.argv[2]))
import deeptutor.api.main
from deeptutor.services.config.capabilities_settings import capabilities_settings_dict
from deeptutor.services.config.loader import get_agent_params, get_chat_params
from deeptutor.services.workspace import get_content_workspace_service
paths = [row['path'] for row in get_content_workspace_service().list_workspaces() if row['workspace_id'] == workspace]
print('STARTED ' + json.dumps({'workspace': workspace, 'paths': paths, 'rounds': get_chat_params()['max_rounds'],
    'book': get_agent_params('book')['max_tokens'], 'settings': bool(capabilities_settings_dict())}))
"""


def start(folder: Path) -> dict:
    done = subprocess.run([sys.executable, "-B", "-c", START, str(HERE), str(folder)], cwd=HERE.parent,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    lines = [line for line in done.stdout.splitlines() if line.startswith("STARTED ")]
    assert lines, done.stderr[-2000:]
    return json.loads(lines[-1][8:])


@pytest.fixture(scope="module")
def first(tmp_path_factory):
    folder = tmp_path_factory.mktemp("first") / "app"
    folder.mkdir()
    return folder, start(folder)


def test_every_small_file_may_be_unreadable(first):
    folder, before = first
    files = [MARKER, SETTINGS + "lightrag.json", SETTINGS + "main.yaml", SETTINGS + "agents.yaml"]
    sound = {name: (folder / name).read_bytes() for name in files}
    try:
        for name, content in sound.items():
            (folder / name).write_bytes(bytes(len(content)))  # what a power cut leaves on Windows
        assert start(folder) == before
        # What was written down on the first run is whole again. The settings stay
        # as they are for whoever wants to see them, and the defaults count.
        assert json.loads((folder / MARKER).read_text("utf-8"))["workspace_id"] == before["workspace"]
        assert not any((folder / SETTINGS / "main.yaml").read_bytes())
        (folder / MARKER).write_bytes(sound[MARKER][: len(sound[MARKER]) // 2])
        assert start(folder) == before
    finally:
        for name, content in sound.items():
            (folder / name).write_bytes(content)


def test_the_workspace_is_found_again_in_a_moved_installation(first, tmp_path):
    folder, before = first
    moved = tmp_path / "moved"
    folder.rename(moved)
    try:
        (moved / MARKER).write_bytes(b"")
        after = start(moved)
        assert after["workspace"] == before["workspace"]
        assert [Path(path) for path in after["paths"]] == [(moved / "data/deeptutor").resolve()]
    finally:
        moved.rename(folder)


def test_a_failed_save_leaves_the_earlier_settings(tmp_path, monkeypatch):
    from deeptutor.services import file_io
    from deeptutor.services.config import capabilities_settings as module

    path = tmp_path / "agents.yaml"
    monkeypatch.setattr(module, "_agents_yaml_path", lambda: path)
    module._write_agents_yaml({"capabilities": {"book": {"max_tokens": 9000}}})

    def full(handle, _path):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(file_io, "_sync_to_disk", full)
    with pytest.raises(OSError):
        module._write_agents_yaml({"capabilities": {}})
    assert module._read_agents_yaml() == {"capabilities": {"book": {"max_tokens": 9000}}}
    assert [item.name for item in tmp_path.iterdir()] == ["agents.yaml"]
