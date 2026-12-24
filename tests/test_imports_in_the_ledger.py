"""A page or a lecture is imported as work of the ledger, also after a restart (ADR 0104)."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
import io
import sys
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [entry for entry in (str(ROOT), str(ROOT / 'upstream/DeepTutor')) if entry not in sys.path]

from fastapi import BackgroundTasks, UploadFile  # noqa: E402

from deeptutor.reading import import_work, ingestion  # noqa: E402
from deeptutor.reading.catalog_store import ReadingCatalogStore  # noqa: E402
from deeptutor.reading.ingestion import ReadingIngestionService  # noqa: E402
from deeptutor.reading.store import ReadingStore  # noqa: E402
from deeptutor.tools.web_fetch import FetchOutcome  # noqa: E402
from integration import background_work as bg  # noqa: E402
from tests.test_background_work_runner import host, pytestmark  # noqa: E402, F401

PAGE = 'https://example.org/enzymes'


class Library:
    """The reading library of one learner, with a provider and pages of its own."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.store = ReadingStore(folder / 'reading')
        self.catalog = ReadingCatalogStore(folder / 'reading')
        self.heard: list[str] = []
        self.pages = {PAGE: '# 酶\n\n酶降低反应的活化能。'}
        self.fetched = 0
        self.hold: str | None = None  # What is understood, or fetched, only when it is let go.
        self.reached, self.go = asyncio.Event(), asyncio.Event()

    def service(self, *_places):
        return ReadingIngestionService(
            self.store, self.catalog, media_chunker=self._pieces, transcriber=self._listen, web_fetcher=self._fetch
        )

    async def _pieces(self, _path):
        return [(float(at), at + 1.0, f'piece {at}'.encode()) for at in range(3)]

    async def _listen(self, sound, **_more):
        self.heard.append(sound.decode())
        await self._waits(self.heard[-1])
        return f'这是{self.heard[-1]}。'

    async def _fetch(self, url, **_more):
        self.fetched += 1
        await self._waits(url)
        text = self.pages.get(url)
        if text:
            return FetchOutcome(ok=True, markdown=text, url=url, title='酶')
        return FetchOutcome(ok=False, error='HTTP 404', reason='gone')

    async def _waits(self, what):
        if what == self.hold:
            self.reached.set()
            await self.go.wait()

    def record(self, material):
        return self.catalog.get_material(material)

    def words(self, material):
        return ' '.join(self.store.unit_text(material, at + 1) for at in range(self.store.manifest(material).unit_count))

    async def ended(self, material, *states):
        while self.record(material).status not in (states or ('ready', 'failed')):
            await asyncio.sleep(0.02)
        return self.record(material)

    async def upload(self, *, reuse=True, name='第三讲.mp4'):
        with mock.patch('deeptutor.services.config.load_config_with_main', return_value={}):
            from deeptutor.api.routers import reading
        later = BackgroundTasks()
        detail = await reading.upload_material(later, UploadFile(io.BytesIO(b'\0' * 3000), filename=name), reuse=reuse)
        return detail.material_id, later


@pytest.fixture
def library(tmp_path, monkeypatch):
    async def measure(_path):
        return 3.0, b'cover'

    here = Library(tmp_path)
    monkeypatch.setattr(ingestion, '_probe_media', measure)
    with mock.patch('deeptutor.services.config.load_config_with_main', return_value={}):
        from deeptutor.api.routers import reading
    monkeypatch.setattr(ingestion, 'ReadingIngestionService', here.service)
    monkeypatch.setattr(reading, 'ReadingIngestionService', here.service)
    monkeypatch.setattr(reading, '_ingestion', here.service)
    monkeypatch.setattr(reading, '_store', lambda: here.store)
    monkeypatch.setattr(reading, '_catalog', lambda: here.catalog)
    monkeypatch.setattr(import_work, '_under_way', {})
    here.routes = reading
    return here


@pytest.fixture
def ledger(host, library):  # noqa: F811
    @contextmanager
    def here(_work):
        yield  # The library is made up, so nobody could find it by its account.
    bg.define_work('reading-import', bg.Kind(import_work._steps, import_work._run, import_work._product, scope=here))
    return host


def run(work):
    return asyncio.run(asyncio.wait_for(work, 40))


async def works():
    return (await bg._call('GET', '', params={'workspace': 'local-admin'}))['work']


async def import_page(library, **more):
    payload = library.routes.UrlImportRequest(urls=[PAGE], **more)
    later = BackgroundTasks()
    told = await library.routes.import_urls(payload, later)
    return told['materials'][0]['material_id'], later


def test_a_lecture_and_a_page_are_imported_as_work_of_the_ledger(ledger, library):
    async def both():
        lecture, later = await library.upload()
        page, also = await import_page(library)
        assert not later.tasks and not also.tasks
        assert (await library.ended(lecture)).status == (await library.ended(page)).status == 'ready'
        while any(work['state'] != 'done' for work in await works()):
            await asyncio.sleep(0.05)
        return lecture, page, {work['title'] for work in await works()}

    lecture, page, titles = run(both())
    assert library.words(lecture) == '这是piece 0。 这是piece 1。 这是piece 2。'
    assert '活化能' in library.words(page)
    assert titles == {'第三讲', 'example.org'}


def test_who_asks_again_meanwhile_joins_it(ledger, library):
    library.hold = 'piece 1'

    async def again():
        lecture, _ = await library.upload()
        await library.reached.wait()
        assert (await library.upload())[0] == lecture
        # A page that was open since an earlier failure still offers this.
        await library.routes.retry_import(lecture, BackgroundTasks())
        library.go.set()
        await library.ended(lecture)
        while any(work['state'] != 'done' for work in await works()):
            await asyncio.sleep(0.05)
        return lecture

    assert library.words(run(again())) == '这是piece 0。 这是piece 1。 这是piece 2。'
    assert library.heard == ['piece 0', 'piece 1', 'piece 2']


def test_what_was_understood_is_not_paid_for_again(library):
    async def fails(sound, **_more):
        library.heard.append(sound.decode())
        if sound == b'piece 1':
            raise RuntimeError('insufficient balance')
        return 'first'

    async def lecture():
        service = library.service()
        source = library.folder / 'lecture.mp4'
        source.write_bytes(b'\0' * 3000)
        record = await service.queue_media(source)
        service._transcriber = fails
        failed = await service.retry(record.material_id)
        assert (failed.status, failed.error_code) == ('failed', 'media_transcription_failed')
        # The learner tops up the account and drops the same file there once more.
        again = await library.service().queue_media(source)
        assert (again.material_id, again.status) == (record.material_id, 'processing')
        return await library.service().retry(record.material_id)

    record = run(lecture())
    assert record.status == 'ready'
    assert library.heard == ['piece 0', 'piece 1', 'piece 1', 'piece 2']
    assert library.words(record.material_id) == 'first 这是piece 1。 这是piece 2。'
    # The pieces belong to the import, not to the finished lecture.
    assert not list(library.store.root.rglob('heard'))


@pytest.mark.parametrize('what', ['piece 1', PAGE])
def test_what_is_deleted_meanwhile_does_not_come_back(ledger, library, what):
    library.hold = what

    async def deleted():
        material, _ = await (import_page(library) if what == PAGE else library.upload())
        await library.reached.wait()
        assert (await library.routes.delete_material(material))['deleted']
        library.go.set()
        await asyncio.sleep(0.5)
        return material

    material = run(deleted())
    assert library.record(material) is None
    assert not list(library.store.root.glob(f'*{material}*'))
    assert len(library.heard) <= 2


def test_a_finished_lecture_stays_as_it_is(library):
    async def twice():
        lecture, later = await library.upload()
        await later()
        words = library.words(lecture)
        assert await library.upload() == (lecture, mock.ANY)
        copy, nothing = await library.upload(reuse=False, name='复习.mp4')
        assert not nothing.tasks
        return lecture, copy, words

    lecture, copy, words = run(twice())
    assert library.heard == ['piece 0', 'piece 1', 'piece 2']
    assert copy != lecture and library.words(copy) == library.words(lecture) == words
    record = library.record(copy)
    assert (record.title, record.source_kind, record.duration_seconds) == ('复习', 'video', 3.0)
    assert copy in record.cover_url and lecture not in record.cover_url
    # Notes on one of them are not on the other, and it stays when the other goes.
    assert run(library.routes.delete_material(lecture))['deleted']
    assert library.words(copy) == words


def test_an_address_that_can_be_read_stays_readable(library):
    async def twice():
        page, later = await import_page(library)
        await later()
        library.pages[PAGE] = ''  # It is gone from the web since.
        assert (await import_page(library))[0] == page
        fetched = library.fetched
        copy, later = await import_page(library, reuse=False)
        library.pages[PAGE] = '# 酶\n\n新的说法。'
        await later()
        return page, copy, fetched

    page, copy, fetched = run(twice())
    assert fetched == 1
    assert (library.record(page).status, library.record(page).title) == ('ready', '酶')
    assert '活化能' in library.words(page)
    assert copy != page and '新的说法' in library.words(copy)


def test_it_is_imported_at_once_while_nobody_keeps_the_ledger(library):
    async def away(*_asked, **_more):
        raise bg.HostAway('starting')

    async def imported():
        with mock.patch('deeptutor.services.background_work.ask', away):
            lecture, later = await library.upload()
            page, also = await import_page(library)
        assert (library.record(lecture).status, library.record(page).status) == ('processing', 'queued')
        await later()
        await also()
        return library.record(lecture).status, library.record(page).status

    assert run(imported()) == ('ready', 'ready')


def test_an_import_that_nobody_goes_on_with_has_failed_and_can_be_tried_again(library, monkeypatch):
    async def queued():
        return library.service().queue_url(PAGE).material_id, library.service().queue_url(PAGE + '/2').material_id

    old, new = run(queued())
    began = library.record(old).updated_at + 1
    monkeypatch.setattr(import_work, '_app_began', began)
    monkeypatch.setattr(import_work, '_looked_through', set())
    clock = mock.Mock(time=lambda: began + 59)
    monkeypatch.setattr(import_work, 'time', clock)
    import_work.tell_interrupted(library.catalog)
    assert library.record(old).status == 'queued'  # The ledger may be about to go on with it.
    with mock.patch('deeptutor.reading.catalog_store.time.time', return_value=began + 5):
        library.catalog.update_material_status(new, 'processing', progress=10)
    clock.time = lambda: began + 61
    import_work.tell_interrupted(library.catalog)
    assert (library.record(old).status, library.record(old).error_code) == ('failed', 'import_interrupted')
    assert library.record(new).status == 'processing'

    async def again():
        later = BackgroundTasks()
        with mock.patch('deeptutor.services.background_work.ask', side_effect=bg.HostAway('starting')):
            told = await library.routes.retry_import(old, later)
        assert told['material']['status'] == 'queued'
        await later()
        return library.record(old).status

    assert run(again()) == 'ready'
