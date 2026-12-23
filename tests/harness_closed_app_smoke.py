"""One run of the backend with the real Host, for tests/test_work_after_a_restart.py."""
import asyncio
from contextlib import suppress
import faulthandler
import json
from pathlib import Path
import sys
import time

# The bundled Python knows neither the folder of a script nor PYTHONPATH.
sys.path[:0] = [str(Path(__file__).resolve().parent)]
from harness_direct_models_smoke import begin_host, choose_model, port, settle  # noqa: E402

PAGES = 160


async def run(first, ask, told):
    """The first run asks and is closed meanwhile. The second only starts, and tells what came of it."""
    from deeptutor.multi_user.context import set_current_user
    from deeptutor.multi_user.paths import local_admin_user
    from deeptutor.services import background_work
    from deeptutor.services.model_selection.runtime import activate_llm_selection
    from integration.background_work import ENDED, HostAway, _call

    async def listed():
        return (await _call('GET', '', params={'workspace': 'local-admin'}))['work']
    while True:
        try:
            await listed()
            break
        except HostAway:
            await asyncio.sleep(0.1)
    background_work.go_on()
    if first:
        set_current_user(local_admin_user())
        activate_llm_selection({'profile_id': 'fixture', 'model_id': 'fixture'})
        await ask()
        await asyncio.sleep(100)
    work, until = [], time.monotonic() + 90  # Sooner than the test gives up, and with what it saw.
    while not work or any(row['state'] not in ENDED for row in work):
        assert time.monotonic() < until, work
        await asyncio.sleep(0.1)
        with suppress(HostAway):  # A single answer can be lost, here as in the work itself.
            work = await listed()
    assert all(row['state'] == 'done' for row in work), work
    set_current_user(local_admin_user())
    print(json.dumps({'titles': [row['title'] for row in work], **await told()}), flush=True)


def notes(_folder, _workspace):
    from deeptutor.learning import material_notes
    from test_material_notes import pdf

    def read():
        return material_notes.read_materials({'b': pdf(PAGES)}, {'b': '生物化学.pdf'}, language='zh')

    async def ask():
        await (await read()).wait(100)

    async def told():
        reading = await read()
        return {'complete': reading.complete, 'unread': reading.notes().unread('b'),
                'left': [path.name for path in material_notes._folder().glob('*.part')]}
    return ask, told


def document(folder, workspace):
    """A PDF that takes its time. The reader is called here and not through the portal, which is not running."""
    from deeptutor.learning import document_work, whole_documents, workspace_sources
    from deeptutor.services.workspace import get_content_workspace_service
    from deeptutor.services.workspace.context import workspace_context
    from scripts import workspace_document_reader as reader

    service = get_content_workspace_service()
    root = service.binding_by_id(workspace).root
    if not (root / 'book.pdf').exists():
        import pymupdf
        with pymupdf.open() as book:
            for number in range(1, PAGES + 1):
                book.new_page().insert_text((20, 40), f'Page {number} explains mark{number:04d}. ' * 3)
            book.save(root / 'book.pdf')

    async def slowly(workspace_id, **request):
        request['max_units'] = min(5, request.get('max_units') or 5)
        with (folder / 'requests.txt').open('a') as log:
            log.write(f'{request.get("start_unit") or ("next" if request.get("cursor") else "first")}\n')
        await asyncio.sleep(0.2)
        return {**reader.handle_request({'root': str(root), 'ocr': 'off', **request}), 'workspace_id': workspace_id}
    workspace_sources._read_document = slowly
    whole_documents.FIRST_SECONDS = document_work._STEP_SECONDS = 1.0
    async def progress():
        with workspace_context(workspace):
            return await workspace_sources.reading_progress(workspace_sources.file_source('book.pdf', 'book.pdf'), whole=True, wait=0.0)

    async def ask():
        while (seen := await progress()).units_read < 60:
            assert seen.state != 'failed', seen
            await asyncio.sleep(0.05)
        print('far enough', flush=True)

    async def told():
        before = (folder / 'requests.txt').read_text()
        seen = await progress()
        await asyncio.sleep(0.5)
        return {'state': seen.state, 'units': seen.units_read, 'again': (folder / 'requests.txt').read_text() != before}
    return ask, told


def book(folder, _workspace):
    """A book of three chapters, whose blocks a stand-in writes. The first run is closed in the second chapter."""
    from contextlib import nullcontext

    from deeptutor.book import engine as engine_module
    from deeptutor.book.models import BlockType, Book, Chapter, Page, Spine
    from test_book_generation import Writer

    engine_module.book_model_scope = lambda *_a, **_k: nullcontext(None)
    engine = engine_module.get_book_engine()
    engine.compiler.options = engine_module.CompilerOptions(phase=1, architect_llm_enabled=False)
    pages = [f'page{number}' for number in range(3)]

    class Slow(Writer):
        async def _generate(self, ctx):
            with (folder / 'blocks.txt').open('a') as log:
                log.write(f'{ctx.page.id}/{ctx.block.id}\n')
            await asyncio.sleep(0.5)
            return await super()._generate(ctx)
    for kind in BlockType:
        if kind != BlockType.USER_NOTE:
            engine.compiler.registry.register(Slow(kind))

    async def no_bridge(*_args, **_more):
        pass
    engine.compiler.attach_bridge_text = no_bridge

    async def ask():
        chapters = [Chapter(id=f'c{at}', title=f'Chapter {at}', summary='s', learning_objectives=['x'], order=at) for at in range(3)]
        engine.storage.save_book(Book(id='closed', title='Enzymes', language='en', knowledge_bases=[]))
        engine.storage.save_spine(Spine(book_id='closed', chapters=chapters))
        for at, page in enumerate(pages):
            engine.storage.save_page(Page(id=page, book_id='closed', chapter_id=f'c{at}', title=page, order=at))
        await engine.resume_book(book_id='closed')
        while sum(block.status.value == 'ready' for block in engine.load_page('closed', pages[1]).blocks) < 2:
            await asyncio.sleep(0.02)
        print('far enough', flush=True)

    async def told():
        return {'states': [engine.load_page('closed', page).status.value for page in pages], 'book': engine.load_book('closed').status.value}
    return ask, told


def library(_folder, _workspace, url=None):
    """A knowledge base is made, and files are added while that is still going on. Closed while the second lot is embedded."""
    import io

    from fastapi import BackgroundTasks, UploadFile

    from deeptutor.api.routers import knowledge as routes
    from deeptutor.multi_user.knowledge_access import current_kb_base_dir
    from deeptutor.services.config import get_model_catalog_service
    from deeptutor.services.rag.service import RAGService

    def prepare(catalog):
        catalog['services']['embedding'].update(active_profile_id='fixture', active_model_id='fixture', profiles=[{
            'id': 'fixture', 'binding': 'custom', 'name': 'Fixture', 'api_key': 'sk-embedding', 'base_url': (url or sys.argv[2]) + '/v1/embeddings',
            'models': [{'id': 'fixture', 'model': 'fixture-embedding', 'name': 'Fixture', 'dimension': '4'}]}])

    def files(letter, count):
        texts = {f'{letter}{number}.md': f'mark-{letter}{number} explains an enzyme.' for number in range(count)}
        return [UploadFile(io.BytesIO(text.encode()), filename=name, size=len(text)) for name, text in texts.items()]

    async def ask():
        get_model_catalog_service().update(prepare)
        later = BackgroundTasks()
        await routes.create_knowledge_base(later, name='生化', files=files('a', 2), rag_provider='llamaindex', pageindex_mode='', search_mode='',
                                           rel_paths=None, indexing_llm='', embedding_model='', storage_workspace_id=None)
        await routes.upload_files('生化', later, files('b', 16), None, None, None, None)
        assert not later.tasks

    async def told():
        base = current_kb_base_dir()
        found = await RAGService(kb_base_dir=str(base)).search('mark-b15', '生化')
        return {'files': sorted(json.loads((base / '生化/metadata.json').read_text('utf-8'))['file_hashes']),
                'progress': routes.ProgressTracker('生化', base).get_progress()['stage'], 'found': 'mark-b15' in str(found)}
    return ask, told


def memory(_folder, _workspace):
    """A long memory is checked part by part, and a second pass waits behind it. Closed during the second part."""
    from deeptutor.services.memory import paths
    from deeptutor.services.memory.consolidator import runs
    from deeptutor.services.memory.document import Document, Entry, parse, serialize
    from deeptutor.services.memory.ids import new_entry_id
    from deeptutor.services.memory.settings import save_memory_settings

    def start(mode):
        return runs.get_run_manager().start(layer='L2', key='notebook', mode=mode, language='zh', budget=3)

    async def ask():
        save_memory_settings({'chunking': {'min_chunk_chars': 1000}})
        path = paths.l2_file('notebook')
        path.parent.mkdir(parents=True, exist_ok=True)
        entries = [Entry(id=new_entry_id(), section='Topics', text=f'mark-{number} ' + 'enzyme ' * 20, refs=['notebook:n']) for number in range(12)]
        path.write_text(serialize(Document(title='notebook memory', sections=[('Topics', entries)])), 'utf-8')
        await start('audit')
        await start('dedup')

    async def told():
        async with asyncio.timeout(20):  # A run hears a moment after the ledger that it has ended.
            while left := [run for run in await runs.get_run_manager().list_for() if run.active]:
                await asyncio.sleep(0.05)
        entries = parse(paths.l2_file('notebook').read_text('utf-8')).all_entries()
        return {'entries': [entry.text.split()[0] for entry in entries], 'left': [run.mode for run in left]}
    return ask, told


def lecture(folder, _workspace):
    """A recording is written down in three pieces. The first run is closed during the second one."""
    from deeptutor.reading import import_work, ingestion
    from deeptutor.services import voice

    async def pieces(path):
        assert path.is_file()
        return [(float(at), at + 1.0, f'piece {at}'.encode()) for at in range(3)]

    async def measured(_path):
        return 3.0, b''

    async def understood(sound, **_more):
        with (folder / 'pieces.txt').open('a') as log:
            log.write(sound.decode() + '\n')
        if sys.argv[3] == 'first' and sound == b'piece 1':
            print('far enough', flush=True)
            await asyncio.sleep(100)
        return f'This is {sound.decode()}.'
    ingestion._chunk_media_audio, ingestion._probe_media, ingestion._probe_stt_configuration = pieces, measured, str
    voice.transcribe_audio_cues = understood

    async def ask():
        source = folder / 'lecture.mp4'
        source.write_bytes(bytes(3000))
        await import_work.begin(await ingestion.ReadingIngestionService().queue_media(source, filename='第三讲.mp4'))

    async def told():
        service = ingestion.ReadingIngestionService()
        record, = service.catalog.list_materials()
        return {'status': record.status, 'words': service.reading_store.unit_text(record.material_id, 1)}
    return ask, told


if __name__ == '__main__':
    place, url, is_first = Path(sys.argv[1]).resolve(), sys.argv[2], sys.argv[3] == 'first'
    _, home = settle(place)
    if is_first:
        choose_model(url + '/v1')
    else:
        faulthandler.dump_traceback_later(110, exit=True)  # Where it hangs, if it is not the work.
    process = begin_host(place, port(), 'http://127.0.0.1:9')
    print('host', process.pid, flush=True)
    try:
        asyncio.run(run(is_first, *{'notes': notes, 'document': document, 'book': book, 'library': library, 'memory': memory, 'lecture': lecture}[sys.argv[4]](place, home)))
    finally:
        process.terminate()
