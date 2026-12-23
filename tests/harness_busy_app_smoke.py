"""The whole app while everything behind the screens is at work, for tests/test_chat_while_busy.py (ADR 0104, cases 16, 24 and 28).

The learner asks before and while a book is written, a textbook is read and
noted, files go into a knowledge base and the memory is checked.
"""
import asyncio
import json
import os
from pathlib import Path
import re
import statistics
import sys
import tempfile
import time

# The bundled Python knows neither the folder of a script nor PYTHONPATH.
sys.path[:0] = [str(Path(__file__).resolve().parent)]
import harness_closed_app_smoke as behind  # noqa: E402
from harness_direct_models_smoke import ROOT, Provider, chain  # noqa: E402

QUESTIONS = 6


class Busy(Provider):
    """Answers the learner at once. What comes from behind the screens takes a second, or waits for ``answers``."""

    def __init__(self):
        super().__init__()
        self.chats, self.others, self.cut, self.waiting = [], 0, 0, 0
        self.answers = asyncio.Event()

    async def take_time(self):
        self.others += 1
        self.waiting += 1
        await asyncio.gather(asyncio.sleep(1), self.answers.wait())
        self.waiting -= 1

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return
        raw, more = b'', True
        while more:
            part = await receive()
            raw, more = raw + part.get('body', b''), part.get('more_body', False)
        body = json.loads(raw or b'{}')

        async def answer(kind, *parts):
            await send({'type': 'http.response.start', 'status': 200, 'headers': [(b'content-type', kind)]})
            for at, part in enumerate(parts):
                await send({'type': 'http.response.body', 'body': part.encode(), 'more_body': at + 1 < len(parts)})

        def chunk(delta, finish=None, **rest):
            return 'data: ' + json.dumps({'id': 'c', 'object': 'chat.completion.chunk', 'created': 1, 'model': body['model'],
                'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}], **rest}, ensure_ascii=False) + '\n\n'
        usage = {'prompt_tokens': 11, 'completion_tokens': 8, 'total_tokens': 19}
        last = chunk({}, 'stop', usage=usage) + 'data: [DONE]\n\n'
        if scope['path'].endswith('/embeddings'):
            await self.take_time()
            texts = [body['input']] if isinstance(body['input'], str) else body['input']
            data = [{'index': at, 'object': 'embedding', 'embedding': [1.0, at + 1.0, 0.5, 0.25]} for at in range(len(texts))]
            return await answer(b'application/json', json.dumps({'object': 'list', 'model': 'fixture-embedding', 'data': data, 'usage': {'prompt_tokens': 1, 'total_tokens': 1}}))
        content = body['messages'][-1]['content']
        text = content if isinstance(content, str) else ' '.join(part.get('text') or '' for part in content)
        if asked := re.findall(r'QUESTION-\w+', text):
            self.chats.append(asked[-1])
            if asked[-1] != 'QUESTION-endless':
                return await answer(b'text/event-stream', chunk({'role': 'assistant', 'content': f'ANSWER to {asked[-1]}'}), last)
            await send({'type': 'http.response.start', 'status': 200, 'headers': [(b'content-type', b'text/event-stream')]})
            await send({'type': 'http.response.body', 'body': chunk({'role': 'assistant', 'content': 'Slowly '}).encode(), 'more_body': True})
            while (await receive())['type'] != 'http.disconnect':
                pass
            self.cut += 1
            return
        await self.take_time()
        from test_material_notes import Model
        said = '{"edits": []}' if 'mark-' in text and 'enzyme' in text else Model.notes(text) if re.search(r'^\[\d+\]', text, re.M) else '{}'
        if not body.get('stream'):
            return await answer(b'application/json', json.dumps({'id': 'c', 'object': 'chat.completion', 'created': 1, 'model': body['model'], 'usage': usage,
                'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': said}, 'finish_reason': 'stop'}]}))
        await answer(b'text/event-stream', chunk({'role': 'assistant', 'content': said}), last)


def loads(folder, app):
    """What the app does behind the screens, each asked for as its screen does it."""
    from deeptutor.book import engine as engine_module
    from deeptutor.book.models import BlockType
    from deeptutor.services.llm import complete
    from test_book_generation import Writer

    asks = [getattr(behind, name)(folder, app.workspace)[0] for name in ('notes', 'document', 'book', 'memory')]
    asks.append(behind.library(folder, app.workspace, app.url)[0])

    class Asking(Writer):
        async def _generate(self, ctx):
            await complete(f'Write {ctx.block.id}', system_prompt='Write.', max_retries=0)
            return await super()._generate(ctx)
    for kind in BlockType:
        if kind != BlockType.USER_NOTE:
            engine_module.get_book_engine().compiler.registry.register(Asking(kind))
    return asks


async def exercise(folder):
    provider = Busy()
    async with chain(folder, True, provider) as app:
        from deeptutor.multi_user.context import set_current_user
        from deeptutor.multi_user.paths import local_admin_user
        from deeptutor.services import background_work
        from deeptutor.services.model_selection.runtime import activate_llm_selection
        from integration.background_work import _call

        async def until(kind, turn=None):
            async with asyncio.timeout(60):
                while True:
                    event = await app.hear()
                    assert event['type'] != 'protocol_error', (event, app.log()[-1500:])
                    if event['type'] == kind and turn in (None, event['turn_id']):
                        return event

        async def first_word(question):
            began = time.monotonic()
            await app.ask(question)
            event = await until('content')
            took = time.monotonic() - began
            done = await until('done', event['turn_id'])
            assert done['metadata']['status'] == 'completed', done
            return took

        async def work():
            return (await _call('GET', '', params={'workspace': 'local-admin'}))['work']

        await first_word('QUESTION-warm')
        quiet = [await first_word(f'QUESTION-quiet{number}') for number in range(QUESTIONS)]

        set_current_user(local_admin_user())
        activate_llm_selection({'profile_id': 'fixture', 'model_id': 'fixture'})
        background_work.go_on()
        asking = [asyncio.create_task(ask()) for ask in loads(folder, app)]
        async with asyncio.timeout(30):
            # Three are all the places that work behind the screens may take at one provider.
            while len({row['kind'] for row in await work()}) < 5 or provider.waiting < 3:
                for task in asking:
                    if task.done():
                        task.result()
                await asyncio.sleep(.05)
        # None of them is answered. Whoever had to wait for one of them would wait for ever.
        for number in range(2):
            await first_word(f'QUESTION-held{number}')

        # The learner stops an answer and asks on at once, in the same conversation.
        await app.ask('QUESTION-endless')
        endless = await until('content')
        await app.stop(endless['turn_id'])
        await app.ask('QUESTION-after', session_id=endless['session_id'])
        ends, words = {}, {}
        async with asyncio.timeout(30):
            while len(ends) < 2:
                event = await app.hear()
                if event['type'] == 'content':
                    words[event['turn_id']] = words.get(event['turn_id'], '') + event['content']
                if event['type'] == 'done':
                    ends[event['turn_id']] = event['metadata']['status']
        after = next(turn for turn in ends if turn != endless['turn_id'])

        provider.answers.set()
        busy = [await first_word(f'QUESTION-busy{number}') for number in range(QUESTIONS)]
        still = sorted({row['kind'] for row in await work() if row['state'] in ('running', 'waiting', 'queued')})

        async with asyncio.timeout(120):
            while any(row['state'] not in ('done', 'failed', 'stopped') for row in await work()):
                await asyncio.sleep(.1)
        await asyncio.gather(*asking)
        # With everything done, nothing may go on asking unseen.
        asked = provider.others + len(provider.chats)
        await asyncio.sleep(2)
        return {'quiet': statistics.median(quiet), 'busy': statistics.median(busy), 'slowest': max(busy), 'still': still,
                'stopped': ends[endless['turn_id']], 'after': (ends[after], words.get(after)), 'late': words.get(endless['turn_id'], ''),
                'asked': provider.chats, 'cut': provider.cut, 'unseen': provider.others + len(provider.chats) - asked,
                'work': sorted((row['kind'], row['state']) for row in await work()), 'others': provider.others}


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='ds-busy-', ignore_cleanup_errors=True) as tmp:
        os.chdir(tmp)
        try:
            print(json.dumps(asyncio.run(exercise(Path(tmp).resolve())), ensure_ascii=False), flush=True)
        finally:
            os.chdir(ROOT)
