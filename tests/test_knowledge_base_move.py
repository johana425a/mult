"""A knowledge base can be moved to another workspace and back again (ADR 0034)."""
import json
from pathlib import Path
import sys
import threading

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "upstream/DeepTutor")]

from deeptutor.knowledge.manager import KnowledgeBaseManager  # noqa: E402
from deeptutor.multi_user import grants, paths  # noqa: E402
from deeptutor.multi_user.context import reset_current_user, set_current_user  # noqa: E402
from deeptutor.multi_user.knowledge_access import current_kb_manager, resolve_kb  # noqa: E402
from deeptutor.services.config.catalog_lock import CatalogUnreadable  # noqa: E402
from deeptutor.services.workspace import (  # noqa: E402
    ContentWorkspaceService,
    WorkspaceError,
    kb_move,
)
from deeptutor.services.workspace.activity import data_activity  # noqa: E402
from deeptutor.services.workspace.context import workspace_context  # noqa: E402
from deeptutor.services.workspace.kb_move import move_kb, preview_kb_move  # noqa: E402
from deeptutor.services.workspace.knowledge import move_aliases, qualified_kb_id  # noqa: E402

RESERVED = "Destination ID is reserved by an earlier knowledge-base move."


@pytest.fixture(autouse=True)
def own_data(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(paths, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(paths, "ADMIN_WORKSPACE_ROOT", data)
    monkeypatch.setattr(paths, "USERS_ROOT", data / "users")
    monkeypatch.setattr(paths, "SYSTEM_ROOT", data / "system")
    monkeypatch.setattr(paths, "_path_services", {})
    monkeypatch.setattr(paths, "_ADMIN_SCOPE_CACHE", None)
    monkeypatch.setattr(grants, "GRANTS_DIR", data / "system/grants")
    token = set_current_user(paths.local_admin_user())
    yield
    reset_current_user(token)


def make(name, text):
    manager = current_kb_manager()
    raw = manager.base_dir / name / "raw"
    raw.mkdir(parents=True)
    (raw / "笔记.md").write_text(text, "utf-8")
    manager.config = manager._load_config()
    manager.config.setdefault("knowledge_bases", {})[name] = {
        "path": name,
        "rag_provider": "llamaindex",
        "status": "ready",
    }
    manager._save_config()


def text_of(kb_id):
    resource = resolve_kb(kb_id)
    return (Path(resource.base_dir) / resource.name / "raw/笔记.md").read_text("utf-8")


@pytest.mark.parametrize("route", [["研究", ""], ["", "研究"], ["研究", "", "归档"]])
def test_it_comes_back_to_a_place_it_was_in(route):
    service = ContentWorkspaceService()
    places = [service.create_workspace(name)["workspace_id"] if name else "" for name in route]
    ids = [qualified_kb_id("生化", place) for place in places]
    with workspace_context(places[0]):
        make("生化", "酶")
    user = service.create_workspace("用它的工作区", resources={"knowledge_bases": [ids[0]]})

    for current, target in zip(ids, [*places[1:], places[0]], strict=True):
        assert preview_kb_move(current, target)["blockers"] == []
        move_kb(current, target)

    assert ids[0] not in move_aliases()
    # A link from any of the places still finds it.
    assert {resolve_kb(kb_id).id for kb_id in ids} == {ids[0]}
    assert text_of(ids[0]) == "酶"
    [row] = [r for r in service._catalog() if r["workspace_id"] == user["workspace_id"]]
    assert row["resources"]["knowledge_bases"] == [ids[0]]


def test_what_is_saved_about_another_one_while_it_is_copied_stays(monkeypatch):
    moved_to = ContentWorkspaceService().create_workspace("研究")["workspace_id"]
    make("生化", "酶")
    make("细胞", "膜")
    root, copy, others = current_kb_manager().base_dir, kb_move._copy_kb, []

    def fail():
        KnowledgeBaseManager(str(root)).update_kb_status("细胞", "error", {"stage": "error"})

    def copy_while_another_one_fails(source, destination):
        # It is saved now, or as soon as the move lets it.
        others.append(threading.Thread(target=fail))
        others[0].start()
        others[0].join(0.5)
        copy(source, destination)

    monkeypatch.setattr(kb_move, "_copy_kb", copy_while_another_one_fails)
    move_kb(qualified_kb_id("生化"), moved_to)
    others[0].join(30)

    left = KnowledgeBaseManager(str(root)).config["knowledge_bases"]
    assert {name: entry["status"] for name, entry in left.items()} == {"细胞": "error"}


def test_the_place_that_it_left_is_not_given_to_another_one():
    service = ContentWorkspaceService()
    moved_to = service.create_workspace("研究")["workspace_id"]
    other = service.create_workspace("别的")["workspace_id"]
    make("生化", "酶")
    move_kb(qualified_kb_id("生化"), moved_to)
    with workspace_context(other):
        make("生化", "另一份")
    other_id = qualified_kb_id("生化", other)

    assert preview_kb_move(other_id, "")["blockers"] == [RESERVED]
    with pytest.raises(WorkspaceError, match="reserved by an earlier"):
        move_kb(other_id, "")
    assert text_of(qualified_kb_id("生化")) == "酶"
    assert text_of(other_id) == "另一份"


def test_what_keeps_it_where_it_is_can_be_said_in_chinese():
    target = ContentWorkspaceService().create_workspace("研究")["workspace_id"]
    make("生化", "酶")
    with workspace_context(target):
        make("生化", "另一份")
    source = qualified_kb_id("生化")
    reasons = {*preview_kb_move(source, "")["blockers"]}
    reasons |= {*preview_kb_move(source, target)["blockers"]}
    with data_activity(), pytest.raises(WorkspaceError) as busy:
        move_kb(source, target)
    reasons |= {str(busy.value), str(CatalogUnreadable())}

    locale = ROOT / "upstream/DeepTutor/web/locales/zh/standalone.json"
    known = json.loads(locale.read_text("utf-8"))
    assert len(reasons) == 4
    assert [reason for reason in reasons if reason.replace("生化", "{{title}}") not in known] == []
