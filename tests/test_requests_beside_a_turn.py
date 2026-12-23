"""What the page asks for beside a turn belongs to the conversation (ADR 0073).

The suggested line and the judgement of a quiz answer are their own requests.
They used the default model, also when the learner had chosen another one: the
judgement failed when the default had no key, and the conversation reached a
provider that the learner had not chosen. A model without eyes was told to read
the pictures of an answer, and judged them unseen.
"""

import asyncio
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from deeptutor.services.llm.config import LLMConfig, get_scoped_llm_config

CHOSEN = {'profile_id': 'own', 'model_id': 'chosen'}
# One white pixel.
PICTURE = {'base64': 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGP4'
                     'DwABAQEAsTj2FAAAAABJRU5ErkJggg==',
           'filename': 'a.png', 'mime_type': 'image/png'}
SESSION = {
    'id': 's1', 'preferences': {'llm_selection': CHOSEN},
    'messages': [
        {'id': 1, 'role': 'user', 'parent_message_id': None, 'content': '酶为什么怕热', 'events': []},
        {'id': 2, 'role': 'assistant', 'parent_message_id': 1, 'content': '高温会破坏它的空间结构。',
         'events': [{'type': 'done', 'metadata': {'status': 'completed'}}]}],
}


def resolve(selection):
    if selection != CHOSEN:
        raise ValueError('Invalid LLM selection: selected profile/model was not found.')
    return LLMConfig(model='chosen', binding='custom', api_key='k'), selection, {}


class BesideATurn(unittest.TestCase):
    def setUp(self):
        self.session = SESSION
        self.asked: list[tuple[str, dict]] = []
        self.pictures = True

        async def read(_session_id):
            return self.session

        def scoped():
            config = get_scoped_llm_config()
            return config.model if config else 'default'

        async def complete(**request):
            self.asked.append((scoped(), request))
            return '为什么这个结论成立？'

        async def stream(**request):
            self.asked.append((scoped(), request))
            yield '✅ 正确'

        def images(_config, _language='en'):
            if not self.pictures:
                raise ValueError('This model does not declare image support.')

        with mock.patch('deeptutor.services.config.load_config_with_main', return_value={}):
            from deeptutor.api.routers import quiz_judge

        async def allowed(_socket):
            return None

        self.judge = quiz_judge
        store = NS(get_session=read, get_session_with_messages=read)
        for patch in (
            mock.patch('deeptutor.services.session.get_session_store', lambda: store),
            mock.patch('deeptutor.services.session.scope.store_scope', lambda _store: NS(cache_key='local')),
            mock.patch('deeptutor.services.model_selection.runtime.resolve_model_selection', resolve),
            mock.patch('deeptutor.services.model_selection.tasks.task_service_configured', return_value=False),
            mock.patch('deeptutor.services.settings.interface_settings.get_response_language', return_value='zh'),
            mock.patch('deeptutor.services.llm.complete', complete),
            mock.patch.object(quiz_judge, 'llm_stream', stream),
            mock.patch('integration.model_image_verification.require_verified_image_config', images),
            mock.patch('deeptutor.api.routers.auth.ws_require_auth', allowed),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    # -- The suggested line -------------------------------------------------

    def hints(self):
        from deeptutor.services import chat_hints, mastery_hints, reading_hints

        for module in (chat_hints, reading_hints, mastery_hints):
            module._cache.clear()
            self.addCleanup(module._cache.clear)
        with (mock.patch.object(reading_hints, '_load_current_material', return_value=('m', '酶', 'text', '活性')),
              mock.patch.object(mastery_hints, '_load_position',
                                return_value=('路径', '', '模块', '酶', 'concept', '', 1, 'kp'))):
            return [
                asyncio.run(chat_hints.get_ask_hint('s1')),
                asyncio.run(reading_hints.get_ask_hint('w', 's1')),
                asyncio.run(mastery_hints.get_ask_hint('p', 's1')),
            ]

    def test_the_suggested_line_comes_from_the_model_of_the_conversation(self):
        self.hints()
        self.assertEqual(['chosen'] * 3, [model for model, _ in self.asked])

    def test_a_conversation_without_a_choice_uses_the_default(self):
        self.session = {**SESSION, 'preferences': {}}
        self.hints()
        self.assertEqual(['default'] * 3, [model for model, _ in self.asked])

    def test_a_removed_model_is_not_replaced_without_a_word(self):
        self.session = {**SESSION, 'preferences': {'llm_selection': {**CHOSEN, 'model_id': 'gone'}}}
        self.assertEqual([''] * 3, [hint['hint'] for hint in self.hints()])
        self.assertEqual([], self.asked)

    def test_the_suggested_line_knows_how_a_long_answer_ends(self):
        """With the beginning alone it asked for chapters that the answer had covered (ADR 0094)."""
        question, answer = SESSION['messages']
        self.session = {**SESSION, 'messages': [question, {**answer, 'content': '第一章讲水。' + '细节。' * 1000 + '第十二章讲复制。'}]}
        self.hints()
        self.assertEqual(3, len(self.asked))
        for _, request in self.asked:
            self.assertRegex(request['prompt'], r'(?s)第一章讲水.*\[… 1814 …\].*第十二章讲复制')
            self.assertIn('[… 2300 …]', request['system_prompt'])

    # -- The judgement --------------------------------------------------------

    def judged(self, **request):
        sent: list[dict] = []

        class Socket:
            async def accept(self):
                pass

            async def close(self, *_, **__):
                pass

            async def receive_json(self):
                return {'question': '什么是 Km？', 'user_answer': '底物浓度', 'language': 'zh',
                        'session_id': 's1', **request}

            async def send_json(self, frame):
                sent.append(frame)

        asyncio.run(self.judge.websocket_quiz_judge(Socket()))
        return sent

    def test_the_judgement_comes_from_the_model_of_the_conversation(self):
        self.assertEqual('done', self.judged()[-1]['type'])
        self.judged(session_id='')
        self.assertEqual(['chosen', 'default'], [model for model, _ in self.asked])

    def test_the_judgement_says_that_the_model_is_gone(self):
        self.session = {**SESSION, 'preferences': {'llm_selection': {**CHOSEN, 'model_id': 'gone'}}}
        sent = self.judged()
        self.assertEqual(['started', 'error'], [frame['type'] for frame in sent])
        self.assertEqual(self.judge.NO_MODEL, sent[-1]['content'])
        self.assertEqual([], self.asked)

    def test_a_picture_reaches_a_model_that_reads_pictures(self):
        self.assertEqual({'type': 'done', 'unseen_pictures': 0},
                         self.judged(user_answer_images=[PICTURE])[-1])
        _, request = self.asked[0]
        text, picture = request['messages'][1]['content']
        self.assertEqual('image_url', picture['type'])
        self.assertIn('请结合图片', text['text'])

    def test_a_model_without_eyes_is_told_what_it_does_not_see(self):
        self.pictures = False
        # The page takes no verdict from a judgement of half the answer.
        self.assertEqual({'type': 'done', 'unseen_pictures': 1},
                         self.judged(user_answer_images=[PICTURE])[-1])
        _, request = self.asked[0]
        self.assertNotIn('messages', request)
        self.assertNotIn('请结合图片', request['prompt'])
        self.assertIn('你看不到', request['prompt'])

    def test_an_answer_nobody_can_see_is_not_judged(self):
        self.pictures = False
        sent = self.judged(user_answer='', user_answer_images=[PICTURE])
        self.assertEqual(self.judge.CANNOT_SEE, sent[-1]['content'])
        # A stored picture that is gone cannot be judged by any model.
        self.pictures = True
        gone = {'url': '/files/attachments/s/a1/gone.png', 'filename': 'gone.png'}
        sent = self.judged(user_answer='', user_answer_images=[gone])
        self.assertIn('is gone', sent[-1]['content'])
        self.assertEqual([], self.asked)
        self.judged(user_answer_images=[gone, PICTURE])
        text, picture = self.asked[0][1]['messages'][1]['content']
        self.assertEqual('image_url', picture['type'])
        self.assertIn('你看不到', text['text'])


if __name__ == '__main__':
    unittest.main()
