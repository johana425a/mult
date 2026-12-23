"""One run of the backend with the real Host, for tests/test_notes_after_a_restart.py."""
import asyncio
import json
from pathlib import Path
import sys

# The bundled Python knows neither the folder of a script nor PYTHONPATH.
sys.path[:0] = [str(Path(__file__).resolve().parent)]
from harness_direct_models_smoke import begin_host, choose_model, port, settle  # noqa: E402

PAGES = 160


def app(folder, url, first):
    """One run of the app. The first asks for the notes, the second only starts."""
    settle(folder)
    if first:
        choose_model(url + '/v1')
    host = begin_host(folder, port(), 'http://127.0.0.1:9')
    print('host', host.pid, flush=True)
    from deeptutor.learning import material_notes
    from deeptutor.multi_user.context import set_current_user
    from deeptutor.multi_user.paths import local_admin_user
    from deeptutor.services import background_work
    from deeptutor.services.model_selection.runtime import activate_llm_selection
    from integration.background_work import HostAway, _call
    from test_material_notes import pdf

    async def work():
        while True:
            try:
                await _call('GET', '', params={'workspace': 'local-admin'})
                break
            except HostAway:
                await asyncio.sleep(0.1)
        background_work.go_on()
        if first:
            set_current_user(local_admin_user())
            activate_llm_selection({'profile_id': 'fixture', 'model_id': 'fixture'})
            reading = await material_notes.read_materials({'b': pdf(PAGES)}, {'b': '生物化学.pdf'}, language='zh')
            await reading.wait(100)
        while True:
            listed = (await _call('GET', '', params={'workspace': 'local-admin'}))['work']
            if not first and listed and all(row['state'] == 'done' for row in listed):
                set_current_user(local_admin_user())
                reading = await material_notes.read_materials({'b': pdf(PAGES)}, {'b': '生物化学.pdf'}, language='zh')
                print(json.dumps({'complete': reading.complete, 'unread': reading.notes().unread('b'),
                                  'titles': [row['title'] for row in listed],
                                  'left': [path.name for path in material_notes._folder().glob('*.part')]}), flush=True)
                host.terminate()
                return
            await asyncio.sleep(0.1)
    asyncio.run(work())


if __name__ == '__main__':
    app(Path(sys.argv[1]).resolve(), sys.argv[2], sys.argv[3] == 'first')
