"""A workspace stays itself when its folder is renamed, moved or copied (ADR 0108)."""
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "upstream/DeepTutor")]

from deeptutor.multi_user import grants, paths  # noqa: E402
from deeptutor.multi_user.context import reset_current_user, set_current_user  # noqa: E402
from deeptutor.learning.storage import LearningStore  # noqa: E402
from deeptutor.services.notebook.service import get_notebook_manager  # noqa: E402
from deeptutor.services.session import get_session_store, sqlite_store  # noqa: E402
from deeptutor.services.session.turn_rejection import describe_rejection  # noqa: E402
from deeptutor.services.storage.file_library import get_file_library_store  # noqa: E402
from deeptutor.services.workspace import ContentWorkspaceService, WorkspaceError  # noqa: E402
from deeptutor.services.workspace import service as workspace_service  # noqa: E402
from deeptutor.services.workspace.context import workspace_context  # noqa: E402
from deeptutor.services.workspace.identity import folder_name  # noqa: E402


def installation(data, monkeypatch):
    """An app without any workspace yet."""
    data.mkdir()
    monkeypatch.setattr(paths, "PROJECT_ROOT", data.parent)
    monkeypatch.setattr(paths, "ADMIN_WORKSPACE_ROOT", data)
    monkeypatch.setattr(paths, "USERS_ROOT", data / "users")
    monkeypatch.setattr(paths, "SYSTEM_ROOT", data / "system")
    monkeypatch.setattr(paths, "_path_services", {})
    monkeypatch.setattr(paths, "_ADMIN_SCOPE_CACHE", None)
    monkeypatch.setattr(grants, "GRANTS_DIR", data / "system/grants")
    monkeypatch.setattr(sqlite_store, "_instances", {})
    monkeypatch.setattr(workspace_service, "_READY_ROOTS", {})
    return ContentWorkspaceService()


@pytest.fixture
def service(tmp_path, monkeypatch):
    app = installation(tmp_path / "data", monkeypatch)
    token = set_current_user(paths.local_admin_user())
    yield app
    reset_current_user(token)


def study(service, folder, name="生化"):
    """A workspace with one conversation."""
    folder.mkdir()
    workspace = service.create_workspace(name, str(folder))["workspace_id"]
    with workspace_context(workspace):
        return workspace, get_session_store()._create_session_sync("酶")["id"]


def owner(workspace, session):
    with workspace_context(workspace):
        return get_session_store()._get_session_sync(session)["preferences"]["workspace_id"]


def rows(service, folder):
    return {row["workspace_id"]: row for row in service.list_workspaces(include_previous_paths=True)
            if row["kind"] == "workspace" and Path(row["path"]).parent == folder}


def test_a_folder_with_a_new_place_is_the_same_workspace(service, tmp_path):
    workspace, session = study(service, tmp_path / "E")
    (tmp_path / "E").rename(tmp_path / "F")
    opened = service.create_workspace("F", str(tmp_path / "F"), resources=None)
    # The name of the folder does not replace the name that the learner chose.
    assert (opened["workspace_id"], opened["display_name"], opened["status"]) == (workspace, "生化", "ready")
    assert owner(workspace, session) == workspace and len(rows(service, tmp_path)) == 1

    # The drive has its first letter again.
    (tmp_path / "F").rename(tmp_path / "E")
    opened = service.create_workspace("期末", str(tmp_path / "E"))
    assert (opened["workspace_id"], opened["display_name"]) == (workspace, "期末")
    assert Path(rows(service, tmp_path)[workspace]["path"]) == tmp_path / "E"


def test_a_name_taken_from_the_folder_follows_the_folder(service, tmp_path):
    workspace, _ = study(service, tmp_path / "生化", name="生化")
    service.update_workspace(workspace, archived=True)
    (tmp_path / "生化").rename(tmp_path / "生物化学")
    opened = service.create_workspace("生物化学", str(tmp_path / "生物化学"))
    assert (opened["workspace_id"], opened["display_name"], opened["archived"]) == (workspace, "生物化学", False)


def test_a_whole_drive_has_its_letter_as_name():
    assert [folder_name(path) for path in ("E:\\", "E:\\生化\\", "/media/usb/生化", "\\\\nas\\study")] == ["E:", "生化", "生化", "study"]


def test_a_copy_is_a_workspace_of_its_own_with_its_conversations(service, tmp_path):
    workspace, session = study(service, tmp_path / "E")
    shutil.copytree(tmp_path / "E", tmp_path / "copy")
    copy = service.create_workspace("副本", str(tmp_path / "copy"))["workspace_id"]
    assert copy != workspace and len(rows(service, tmp_path)) == 2
    assert (owner(copy, session), owner(workspace, session)) == (copy, workspace)


@pytest.mark.parametrize("arrival", ["another", "copy"])
def test_the_place_that_a_folder_left_is_free_for_another(service, tmp_path, arrival):
    workspace, session = study(service, tmp_path / "E")
    with workspace_context(workspace):
        assert get_notebook_manager() and get_file_library_store() and LearningStore()
    (tmp_path / "E").rename(tmp_path / "F")
    service.create_workspace("F", str(tmp_path / "F"))
    # The drive letter now belongs to another drive.
    (tmp_path / "E").mkdir() if arrival == "another" else shutil.copytree(tmp_path / "F", tmp_path / "E")
    second = service.create_workspace("E", str(tmp_path / "E"))
    assert second["workspace_id"] != workspace and second["status"] == "ready"
    first = rows(service, tmp_path)[workspace]
    assert first["path"] == str(tmp_path / "F") and first["previous_paths"] == []
    assert owner(workspace, session) == workspace

    # The app still knows the files that the first folder had here.
    with workspace_context(second["workspace_id"]):
        assert get_session_store()._create_session_sync("糖")["id"]
        get_notebook_manager().create_notebook("错题")
        LearningStore().load("酶")
        with get_file_library_store()._connect() as library:
            library.execute("SELECT count(*) FROM library_files")

    # The drives change their letters, and nobody tells the app.
    (tmp_path / "E").rename(tmp_path / "G")
    (tmp_path / "F").rename(tmp_path / "E")
    assert owner(second["workspace_id"], session) == second["workspace_id"]


def test_a_folder_from_another_computer_keeps_its_workspace(service, tmp_path, monkeypatch):
    workspace, session = study(service, tmp_path / "E")
    other = installation(tmp_path / "other", monkeypatch)
    assert other.create_workspace("生化", str(tmp_path / "E"))["workspace_id"] == workspace
    assert owner(workspace, session) == workspace


def test_a_folder_that_cannot_say_whose_it_is_gets_a_new_workspace(service, tmp_path):
    workspace, _ = study(service, tmp_path / "E")
    database = tmp_path / "E/.deeptutor/data/user/chat_history.db"
    (tmp_path / "E").rename(tmp_path / "F")
    (tmp_path / "F" / database.relative_to(tmp_path / "E")).write_bytes(b"\0" * 5000)
    assert service.create_workspace("F", str(tmp_path / "F"))["workspace_id"] != workspace


def test_a_workspace_that_the_app_moved_is_still_opened_at_its_new_place_only(service, tmp_path):
    workspace, _ = study(service, tmp_path / "E")
    service.migrate_workspace(workspace, str(tmp_path / "F"))
    with pytest.raises(WorkspaceError, match="This workspace moved"):
        service.create_workspace("E", str(tmp_path / "E"))


@pytest.mark.parametrize("language, words", [("zh", "接上它所在的磁盘"), ("en", "Connect its drive"), ("ja", "ドライブを接続")])
def test_a_question_without_its_folder_says_what_is_missing(service, tmp_path, language, words):
    workspace, _ = study(service, tmp_path / "E")
    (tmp_path / "E").rename(tmp_path / "away")
    with pytest.raises(WorkspaceError) as caught, workspace_context(workspace):
        pass
    refusal = describe_rejection(caught.value, language=language)
    assert words in refusal["content"]
    assert (refusal["metadata"]["reason"], refusal["metadata"]["retryable"]) == ("workspace_folder_missing", True)


def test_a_folder_that_takes_no_files_is_named(service, tmp_path, monkeypatch):
    workspace, _ = study(service, tmp_path / "E")
    monkeypatch.setattr(workspace_service, "_READY_ROOTS", {})
    monkeypatch.setattr(Path, "touch", lambda *_args, **_options: (_ for _ in ()).throw(PermissionError(13, "denied")))
    with pytest.raises(WorkspaceError) as caught, workspace_context(workspace):
        pass
    assert describe_rejection(caught.value)["metadata"]["reason"] == "workspace_folder_read_only"
