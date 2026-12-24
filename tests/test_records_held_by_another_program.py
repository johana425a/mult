"""A file of the learner that Windows refuses to open for a moment is not taken for an empty one.

A virus scanner, or the app itself while it replaces the file, holds it for a few
milliseconds. A list that was read as empty at that moment was written back with
the new entry only.
"""
from __future__ import annotations

import builtins
import io
import json
import os
from contextlib import contextmanager
from pathlib import Path

import pytest
from deeptutor.book.learning_overlay import BookLearningOverlay
from deeptutor.book.models import LearningCapture, Page, Progress
from deeptutor.book.storage import BookStorage
from deeptutor.co_writer.storage import CoWriterStorage
from deeptutor.reading.models import Annotation
from deeptutor.reading.store import ReadingStore
from deeptutor.services import file_io
from deeptutor.services.cli_apps import state as cli_apps
from deeptutor.services.codex_auth.storage import CodexCredentialStore
from deeptutor.services.config.model_catalog import ModelCatalogService
from deeptutor.services.config.settings_draft import SettingsDraftService
from deeptutor.services.courses import CourseService
from deeptutor.services.llm import spending_limit
from deeptutor.services.mcp import config as mcp_config
from deeptutor.services.mcp import secrets as mcp_secrets
from deeptutor.services.mcp import user_config as own_servers
from deeptutor.services.memory.consolidator import meta as memory_meta
from deeptutor.services.memory.snapshot import store as memory_state
from deeptutor.services.notebook.service import NotebookManager, RecordType
from deeptutor.services.partner_groups import store as group_store
from deeptutor.services.partner_groups.models import PartnerGroupConfig
from deeptutor.services.partners import drafts as partner_drafts
from deeptutor.services.partners import links
from deeptutor.services.path_service import PathService
from deeptutor.services.settings import interface_settings
from deeptutor.services.storage.file_library import FileLibraryStore
from deeptutor.visualizers.store import VisualizerStore


@pytest.fixture
def held(monkeypatch):
    """`with held(file):` refuses the first attempt to read the file, `times` more of them if asked."""
    monkeypatch.setattr(file_io.time, 'sleep', lambda _seconds: None)
    real_open, real_replace = io.open, os.replace

    @contextmanager
    def hold(file: Path, times: int = 1, replacing: bool = False):
        left = [times]

        def refuse(path):
            if left[0] and Path(os.fspath(path)).name == file.name:
                left[0] -= 1
                raise PermissionError(13, 'Permission denied', str(path))

        def opened(path, mode='r', *args, **kwargs):
            if not replacing and isinstance(path, (str, os.PathLike)) and 'r' in mode:
                refuse(path)
            return real_open(path, mode, *args, **kwargs)

        def replaced(source, target, **kwargs):
            if replacing:
                refuse(target)
            return real_replace(source, target, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(io, 'open', opened)
            patch.setattr(builtins, 'open', opened)
            patch.setattr(os, 'replace', replaced)
            yield
        assert left[0] == 0, 'the file was not asked for'
    return hold


@pytest.fixture
def paths(tmp_path, monkeypatch):
    service = PathService(workspace_root=tmp_path / 'home')
    monkeypatch.setattr(interface_settings, 'get_path_service', lambda: service)
    return service


def test_the_settings_keep_what_was_not_changed(paths, held):
    file = paths.get_settings_file('interface')
    interface_settings.update_ui_settings({'language': 'zh', 'theme': 'glass'})
    with held(file):
        assert interface_settings.get_ui_settings()['language'] == 'zh'
    with held(file):
        interface_settings.set_ui_setting('theme', 'dark')
    with held(file, replacing=True):  # An answer that begins has it open at this moment.
        interface_settings.set_ui_setting('sidebar_width', 240)
    saved = json.loads(file.read_text('utf-8'))
    assert (saved['language'], saved['theme'], saved['sidebar_width']) == ('zh', 'dark', 240)


def test_a_change_fails_rather_than_drop_the_other_settings(paths, held):
    file = paths.get_settings_file('interface')
    interface_settings.update_ui_settings({'language': 'zh', 'theme': 'glass'})
    before = file.read_bytes()
    with held(file, times=5), pytest.raises(PermissionError):
        interface_settings.set_ui_setting('theme', 'dark')
    assert file.read_bytes() == before
    file.write_text('{"language": "zh"', 'utf-8')  # A damaged one is replaced as before.
    interface_settings.set_ui_setting('theme', 'dark')
    assert json.loads(file.read_text('utf-8')) == {'theme': 'dark'}


def test_connected_models_stay(tmp_path, held):
    catalog = ModelCatalogService(tmp_path / 'model_catalog.json')
    draft = SettingsDraftService(tmp_path / 'settings_draft.json')

    def add(name):
        catalog.update(lambda stored: stored['connections'].append({'id': name, 'name': name, 'binding': 'openai'}))
    add('one')
    with held(catalog.path):
        add('two')
    with held(catalog.path, replacing=True):
        add('three')
    assert [row['id'] for row in catalog.load()['connections']] == ['one', 'two', 'three']
    draft.save({'extensions': {'memory': {'on': True}}})
    with held(draft.path):
        assert draft.load()['extensions'] == {'memory': {'on': True}}
    with held(draft.path, replacing=True):
        draft.save({'extensions': {'memory': {'on': False}}})
    assert draft.load()['extensions'] == {'memory': {'on': False}}


def test_courses_stay(tmp_path, held):
    courses = CourseService(root=tmp_path)
    courses.create(name='生化')
    with held(courses.index_file):
        courses.create(name='细胞')
    assert sorted(course.name for course in courses.list_courses()) == ['生化', '细胞']


def test_marks_and_kept_places_of_a_document_stay(tmp_path, held):
    source = tmp_path / 'lecture.txt'
    source.write_text('Km rises, Vmax stays.', 'utf-8')
    store = ReadingStore(tmp_path / 'library')
    material = store.ingest(source).material_id

    def mark(name):
        store.save_annotation(material, Annotation(annotation_id=name, locator=1, quote='Km rises', note=name))
    mark('first')
    store.add_bookmark(material, 1, 'here')
    with held(store._state_path(material, 'annotations')):
        mark('second')
    assert sorted(row.annotation_id for row in store.annotations(material)) == ['first', 'second']
    with held(store._state_path(material, 'bookmarks')):
        assert [row.label for row in store.bookmarks(material)] == ['here']


def test_a_book_keeps_its_chapters_and_the_learners_place(tmp_path, held):
    service = PathService(workspace_root=tmp_path / 'home')
    for store in (BookStorage(path_service=service), BookLearningOverlay(service)):
        store.save_progress(Progress(book_id='bk', visited_page_ids=['p1', 'p2'], score=7))
        store.upsert_learning_capture(LearningCapture(id='one', book_id='bk', page_id='p1'))
        progress = (service.get_book_progress_file('bk') if isinstance(store, BookStorage) else store._progress_path('bk'))
        captures = (store.get_learning_captures_path('bk') if isinstance(store, BookStorage) else store._captures_path('bk'))
        with held(progress):
            assert store.load_progress('bk').score == 7
        with held(captures):
            store.upsert_learning_capture(LearningCapture(id='two', book_id='bk', page_id='p2'))
        assert sorted(row.id for row in store.load_learning_captures('bk')) == ['one', 'two']
    book = BookStorage(path_service=service)
    for number in (1, 2):
        book.save_page(Page(id=f'p{number}', book_id='bk', chapter_id=f'c{number}', title=f'{number}', order=number))
    with held(service.get_book_page_file('bk', 'p1')):
        assert [page.id for page in book.list_pages('bk')] == ['p1', 'p2']


def test_a_draft_and_the_links_of_a_partner_stay(tmp_path, held, monkeypatch):
    monkeypatch.setattr(links, 'get_partner_dir', lambda partner: tmp_path / partner)
    code = links.issue_link_code('tutor', 'one').code
    with held(tmp_path / 'tutor' / 'channel_links.json'):
        links.issue_link_code('tutor', 'two')
    assert links.redeem_link_code('tutor', code, channel='telegram', sender_id='7') == 'one'
    writer = CoWriterStorage(path_service=PathService(workspace_root=tmp_path / 'home'))
    document = writer.create_document(title='Essay', content='text')
    with held(writer.manifest_path(document.id)):
        assert writer.load_document(document.id).content == 'text'
    # One that stays held is not a deleted one: the page would say so, and a chat would write its note anew.
    with held(writer.manifest_path(document.id), times=5), pytest.raises(PermissionError):
        writer.load_document(document.id)
    with held(writer.manifest_path(document.id), times=5):
        assert writer.list_documents() == []
    assert writer.load_document('gone') is None


def test_connected_tools_and_their_keys_stay(tmp_path, held, monkeypatch):
    shared, own = tmp_path / 'shared-servers.json', tmp_path / 'own-servers.json'
    monkeypatch.setattr(mcp_config, 'mcp_config_path', lambda: shared)
    monkeypatch.setattr(own_servers, 'user_mcp_path', lambda _owner: own)
    servers = mcp_config.MCPConfig.model_validate({'servers': {'notes': {'url': 'https://notes.invalid/mcp'}}})
    mcp_config.save_mcp_config(servers)
    with held(shared):
        assert list(mcp_config.load_mcp_config().servers) == ['notes']
    with held(shared, replacing=True):
        mcp_config.save_mcp_config(servers)
    own.write_bytes(shared.read_bytes())
    with held(own):
        assert list(own_servers._read_raw('me').servers) == ['notes']

    monkeypatch.setattr(mcp_secrets, '_secrets_dir', lambda _owner: tmp_path)
    file = mcp_secrets._secrets_file('me', 'notes')
    mcp_secrets.store_secrets('me', 'notes', {'one': 'first'})
    with held(file):
        mcp_secrets.store_secrets('me', 'notes', {'two': 'second'})
    with held(file, replacing=True):
        mcp_secrets.store_secrets('me', 'notes', {'three': 'third'})
    assert mcp_secrets.configured_fields('me', 'notes') == {'one', 'two', 'three'}


def test_a_tool_is_not_added_to_a_list_that_cannot_be_read(tmp_path, held, monkeypatch):
    own = tmp_path / 'own-servers.json'
    monkeypatch.setattr(own_servers, 'user_mcp_path', lambda _owner: own)
    own_servers._write_raw('me', mcp_config.MCPConfig.model_validate({'servers': {'notes': {'url': 'https://notes.invalid/mcp'}}}))
    with held(own, times=5), pytest.raises(PermissionError):
        own_servers._read_raw('me')


def test_choices_about_programs_and_drawings_stay(tmp_path, held, monkeypatch):
    monkeypatch.setattr(cli_apps, 'prefs_path', lambda _owner: tmp_path / 'apps.json')
    cli_apps.set_app_enabled('me', 'one', False)
    with held(tmp_path / 'apps.json'):
        cli_apps.set_app_enabled('me', 'two', False)
    with held(tmp_path / 'apps.json', replacing=True):
        cli_apps.set_app_enabled('me', 'three', False)
    assert cli_apps.disabled_apps('me') == {'one', 'two', 'three'}
    drawings = VisualizerStore(root=tmp_path / 'visualizers', state_file=tmp_path / 'visualizers.json')
    drawings.save_state({'installed': [], 'disabled': ['one'], 'uninstalled': []})
    with held(drawings.state_file):
        drawings.set_enabled('two', False)
    assert drawings.state()['disabled'] == ['one', 'two']


def test_what_the_memory_has_seen_is_not_read_and_paid_for_again(tmp_path, held, monkeypatch):
    monkeypatch.setattr(memory_meta, 'l2_meta_path', lambda _surface: tmp_path / 'chat.meta.json')
    monkeypatch.setattr(memory_state, 'state_file', lambda _surface: tmp_path / 'chat.state.json')
    memory_meta.save_l2_meta('chat', seen_entity_refs={'one', 'two'})
    with held(tmp_path / 'chat.meta.json'):
        assert memory_meta.load_l2_meta('chat').seen_entity_refs == {'one', 'two'}
    memory_state.save_state('chat', fingerprints={'one': 'a'}, labels={}, last_refresh='2026-12-23')
    with held(tmp_path / 'chat.state.json'):
        assert memory_state.load_state('chat')['fingerprints'] == {'one': 'a'}


def test_a_notebook_stays_readable(tmp_path, held):
    notebooks = NotebookManager(str(tmp_path / 'notebooks'))
    first = notebooks.create_notebook('错题')['id']
    with held(notebooks.index_file):
        notebooks.create_notebook('摘录')
    assert sorted(row['name'] for row in notebooks.list_notebooks()) == ['摘录', '错题']
    with held(notebooks._get_notebook_file(first)):
        notebooks.add_record([first], RecordType.CHAT, title='酶', user_query='Km?', output='Km rises.')
    assert [row['title'] for row in notebooks.get_records(first)] == ['酶']


def test_a_sign_in_and_a_library_file_stay(tmp_path, held):
    signed_in = CodexCredentialStore(tmp_path / 'account')
    signed_in.save_catalog_cache({'models': ['one']})
    cache = signed_in.catalog_cache_path
    with held(cache):
        assert signed_in.load_catalog_cache()['models'] == ['one']
    with held(cache, replacing=True):
        signed_in.save_catalog_cache({'models': ['two']})
    assert signed_in.load_catalog_cache()['models'] == ['two']
    library = FileLibraryStore(tmp_path / 'library.db', tmp_path / 'files')
    with held(tmp_path / 'files' / 'lecture.pdf', replacing=True):
        library._write_file('lecture.pdf', b'%PDF')
    assert (tmp_path / 'files' / 'lecture.pdf').read_bytes() == b'%PDF'


def test_a_group_of_partners_and_a_partner_in_the_making_stay(paths, held, monkeypatch):
    for module in (group_store, partner_drafts):
        monkeypatch.setattr(module, 'get_current_path_service', lambda: paths)
    groups, drafts = group_store.PartnerGroupStore(), partner_drafts.PartnerDraftStore()
    draft = drafts.create({'name': '导师', 'soul': 'patient'})
    file = drafts._path(draft.draft_id)
    with held(file):
        assert drafts.get(draft.draft_id).name == '导师'
    with held(file, replacing=True):
        drafts.mark_created(draft, 'tutor')
    assert drafts.get(draft.draft_id).status == 'created'
    group = PartnerGroupConfig(group_id='a' * 32, owner_id=draft.owner_id, name='小组', member_ids=['tutor', 'critic'])
    groups.save(group)
    file = groups.group_dir(group.group_id) / 'config.json'
    with held(file):
        assert [row.name for row in groups.list()] == ['小组']
    with held(file, replacing=True):
        groups.save(group)


def test_the_spending_limit_holds_at_that_moment_too(tmp_path, held):
    ledger = tmp_path / 'usage.sqlite3'
    spending_limit.set_monthly_limit(5, ledger)
    with held(tmp_path / 'spending-limit.json'):
        assert spending_limit.monthly_limit(ledger) == 5
