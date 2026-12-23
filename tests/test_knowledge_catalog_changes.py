"""Changes of the list of knowledge bases do not take each other away (ADR 0034)."""
import json
from pathlib import Path
import subprocess
import sys
import threading
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "upstream/DeepTutor")]

from deeptutor.knowledge import manager as manager_module  # noqa: E402
from deeptutor.knowledge.manager import KnowledgeBaseManager  # noqa: E402
from deeptutor.services import file_io  # noqa: E402
from deeptutor.services.config.knowledge_base_config import (  # noqa: E402
    KnowledgeBaseConfigService,
)
from deeptutor.services.rag.kb_paths import resolve_kb_dir  # noqa: E402
from deeptutor.services.rag.provider_binding import load_kb_config_entry  # noqa: E402

VAULT = {"path": "我的笔记库", "type": "obsidian", "vault_path": "D:/笔记", "status": "ready"}


@pytest.fixture
def library(tmp_path, monkeypatch):
    # Every reading looks at the file and the folders again.
    monkeypatch.setattr(manager_module, "_CATALOG_CACHE_SECONDS", 0)
    for name in ("物理", "化学"):
        (tmp_path / name / "raw").mkdir(parents=True)
    entries = {
        name: {"path": name, "description": f"{name}课", "status": "processing"}
        for name in ("物理", "化学")
    }
    write(tmp_path, {"knowledge_bases": {**entries, "我的笔记库": VAULT}})
    return tmp_path


def write(root, catalog):
    (root / "kb_config.json").write_text(json.dumps(catalog, ensure_ascii=False), "utf-8")


def saved(root):
    return json.loads((root / "kb_config.json").read_text("utf-8"))


def status_of(root, name):
    return saved(root)["knowledge_bases"][name]["status"]


def meanwhile(action):
    """Another thread does this now, or as soon as it is let in."""
    thread = threading.Thread(target=action)
    thread.start()
    thread.join(0.5)
    return thread


def finish(root, name):
    KnowledgeBaseManager(str(root)).update_kb_status(name, "ready", {"stage": "completed"})


def test_a_finished_one_stays_finished_while_the_page_looks_at_the_list(library):
    page = KnowledgeBaseManager(str(library))
    check, others = manager_module._reconcile_embedding_flags, []

    def finds_the_new_index(entries, base_dir=None):
        if others:
            return check(entries, base_dir)
        others.append(None)
        others.append(meanwhile(lambda: finish(library, "物理")))
        return True

    with mock.patch.object(manager_module, "_reconcile_embedding_flags", finds_the_new_index):
        page.get_info("物理")
        others[1].join()

    assert status_of(library, "物理") == "ready"


CHANGES = {
    "manager": (lambda root: finish(root, "物理"), lambda root: status_of(root, "物理") == "ready"),
    "another manager": (
        lambda root: finish(root, "化学"),
        lambda root: status_of(root, "化学") == "ready",
    ),
    "settings": (
        lambda root: KnowledgeBaseConfigService(root / "kb_config.json").set_default_kb("化学"),
        lambda root: saved(root)["defaults"]["default_kb"] == "化学",
    ),
}


@pytest.mark.parametrize(
    "first, second",
    [
        ("manager", "another manager"),
        ("manager", "settings"),
        ("settings", "manager"),
    ],
)
def test_two_changes_at_the_same_moment_are_both_kept(library, monkeypatch, first, second):
    others = []

    def write_while_another_one_changes_it(path, payload, real=file_io.atomic_write_json):
        if not others:
            others.append(None)
            others.append(meanwhile(lambda: CHANGES[second][0](library)))
        real(path, payload)

    monkeypatch.setattr(manager_module, "atomic_write_json", write_while_another_one_changes_it)
    monkeypatch.setattr(file_io, "atomic_write_json", write_while_another_one_changes_it)
    CHANGES[first][0](library)
    others[1].join()

    assert CHANGES[first][1](library)
    assert CHANGES[second][1](library)


@pytest.mark.parametrize(
    "reader",
    [
        lambda manager: manager.get_info("物理", default_name="物理"),
        lambda manager: manager.get_kb_entry("物理"),
        lambda manager: manager.get_kb_status("物理"),
        lambda manager: manager.get_metadata("物理"),
        lambda manager: manager.get_raw_path("物理"),
        lambda manager: manager.list_knowledge_bases(),
    ],
)
def test_a_reader_of_the_same_manager_does_not_take_a_change_away(library, reader):
    manager, others = KnowledgeBaseManager(str(library)), []

    def save_while_another_one_reads(save=manager._save_config):
        others.append(meanwhile(lambda: reader(manager)))
        save()

    with mock.patch.object(manager, "_save_config", save_while_another_one_reads):
        manager.update_kb_status("物理", "ready", {"stage": "completed"})
        for thread in others:
            thread.join()

    assert status_of(library, "物理") == "ready"


IN_ANOTHER_PROCESS = """
import sys
from pathlib import Path
sys.path[:0] = sys.argv[2:]
from deeptutor.services.config.catalog_lock import catalog_lock, read_catalog
from deeptutor.services.file_io import atomic_write_json
path = Path(sys.argv[1])
with catalog_lock(path):
    catalog = read_catalog(path)
    print("mine", flush=True)
    sys.stdin.readline()
    catalog["knowledge_bases"]["化学"]["status"] = "ready"
    atomic_write_json(path, catalog)
"""


def test_a_change_waits_for_the_one_of_another_process(library):
    child = subprocess.Popen(
        [sys.executable, "-c", IN_ANOTHER_PROCESS, str(library / "kb_config.json"), *sys.path[:2]],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        cwd=library,
        text=True,
    )
    with child:
        assert child.stdout.readline().strip() == "mine"
        waiting = meanwhile(lambda: finish(library, "物理"))
        assert status_of(library, "物理") == "processing"
        child.stdin.write("\n")
        child.stdin.flush()
        waiting.join()
    assert child.returncode == 0
    assert status_of(library, "物理") == status_of(library, "化学") == "ready"


@pytest.mark.parametrize(
    ("updated_at", "stage", "status"),
    [
        ("2000-01-01T00:00:00", "processing_documents", "ready"),
        ("2000-01-01T00:00:00", "error", "processing"),
        ("2999-01-01T00:00:00", "processing_documents", "processing"),
    ],
)
def test_one_that_can_be_searched_is_ready_after_a_restart(
    library, monkeypatch, updated_at, stage, status
):
    monkeypatch.setattr(
        manager_module, "has_ready_provider_index", lambda folder, _: folder.name == "物理"
    )
    catalog = saved(library)
    for name in ("物理", "化学"):
        catalog["knowledge_bases"][name] |= {"updated_at": updated_at, "progress": {"stage": stage}}
    write(library, catalog)

    KnowledgeBaseManager(str(library)).list_knowledge_bases()

    assert status_of(library, "物理") == status
    assert status_of(library, "化学") == "processing"


def test_a_list_that_cannot_be_read_is_not_taken_for_an_empty_one(library, monkeypatch):
    manager = KnowledgeBaseManager(str(library))
    names, before = manager.list_knowledge_bases(), saved(library)
    settings = KnowledgeBaseConfigService(library / "kb_config.json")
    real_open = open

    def held_by_another_program(file, *args, **kwargs):
        if Path(str(file)).name == "kb_config.json":
            raise PermissionError(13, "Permission denied", str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(file_io.time, "sleep", lambda _seconds: None)
    with mock.patch("io.open", held_by_another_program):
        with mock.patch("builtins.open", held_by_another_program):
            for change in (
                lambda: manager.update_kb_status("物理", "ready"),
                lambda: finish(library, "物理"),
                lambda: settings.set_default_kb("化学"),
            ):
                with pytest.raises(RuntimeError, match="cannot be read at the moment"):
                    change()
            # The page keeps what it knew.
            assert manager.list_knowledge_bases() == names

    assert saved(library) == before
    finish(library, "物理")
    assert status_of(library, "物理") == "ready"
    assert saved(library)["knowledge_bases"]["我的笔记库"] == VAULT


def test_a_damaged_list_is_kept_and_the_folders_are_found_again(library):
    (library / "物理/rag_storage").mkdir()
    damaged = (library / "kb_config.json").read_text("utf-8")[:-20]
    (library / "kb_config.json").write_text(damaged, "utf-8")

    assert KnowledgeBaseManager(str(library)).list_knowledge_bases() == ["物理"]

    [kept] = library.glob("kb_config.damaged-*.json")
    assert kept.read_text("utf-8") == damaged
    assert list(saved(library)["knowledge_bases"]) == ["物理"]


def test_one_folder_that_cannot_be_looked_at_does_not_empty_the_list(library):
    unreadable = mock.Mock(side_effect=OSError("The drive is not ready"))
    with mock.patch.object(manager_module, "has_ready_provider_index", unreadable):
        manager = KnowledgeBaseManager(str(library))
        assert set(manager.list_knowledge_bases()) == {"物理", "化学", "我的笔记库"}
        assert manager.get_kb_entry("物理")["description"] == "物理课"
    assert saved(library)["knowledge_bases"]["我的笔记库"] == VAULT


def test_what_is_saved_while_a_folder_is_deleted_stays(library):
    real, others = manager_module.shutil.rmtree, []

    def delete_slowly(path, **options):
        # Nobody has to wait for the deletion.
        other = threading.Thread(target=lambda: finish(library, "化学"), daemon=True)
        other.start()
        other.join(30)
        others.append(other.is_alive())
        real(path, **options)

    with mock.patch.object(manager_module.shutil, "rmtree", delete_slowly):
        KnowledgeBaseManager(str(library)).delete_knowledge_base("物理", confirm=True)

    assert others == [False]
    assert set(saved(library)["knowledge_bases"]) == {"化学", "我的笔记库"}
    assert status_of(library, "化学") == "ready"


def test_every_reader_gets_the_same_list(library):
    entries = saved(library)["knowledge_bases"]
    entries["物理"]["rag_provider"] = "lightrag"
    entries["外面的"] = {"type": "linked", "external_path": "D:/资料", "rag_provider": "lightrag"}
    write(library, {"knowledge_bases": entries})

    assert load_kb_config_entry(library, "物理")["rag_provider"] == "lightrag"
    assert load_kb_config_entry(library, "没有") == {}
    assert load_kb_config_entry(library / "没有", "物理") == {}
    assert resolve_kb_dir(library, "外面的") == Path("D:/资料")
    assert resolve_kb_dir(library, "物理") == library / "物理"
