"""Agents connected from this computer: nothing they say is lost (ADR 0075)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'upstream' / 'DeepTutor'))
sys.path.insert(0, str(ROOT))

from deeptutor.capabilities.subagent.tools import ConsultSubagentTool  # noqa: E402
from deeptutor.services.subagent import consulting  # noqa: E402
from deeptutor.services.subagent.claude_code import ClaudeCodeBackend  # noqa: E402
from deeptutor.services.subagent.process import resolve_cli_command, stream_process_lines  # noqa: E402
from deeptutor.services.subagent.types import ConsultResult, SubagentEvent  # noqa: E402

GONE = 'No conversation found with session ID: old'
# As npm writes it (cmd-shim 7).
SHIM = r'''@ECHO off
GOTO start
:find_dp0
SET dp0=%~dp0
EXIT /b
:start
SETLOCAL
CALL :find_dp0

IF EXIST "%dp0%\node.exe" (
  SET "_prog=%dp0%\node.exe"
) ELSE (
  SET "_prog=node"
  SET PATHEXT=%PATHEXT:;.JS;=;%
)

endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\node_modules\@agent\cli.js" %*
'''


def lines(*command: str) -> list[tuple[str, str]]:
    async def collect():
        return [item async for item in stream_process_lines(command)]

    return asyncio.run(asyncio.wait_for(collect(), 60))


class ProcessOutput(unittest.TestCase):
    def test_a_line_of_any_length_arrives_with_everything_after_it(self):
        script = ('import sys; print("a"); print("酶" * 200_000); print(); print("b", file=sys.stderr); '
                  'print("c\\r"); print("end", end="")')
        output = lines(sys.executable, '-X', 'utf8', '-c', script)
        self.assertEqual(['a', '酶' * 200_000, '', 'c', 'end'], [text for channel, text in output if channel == 'stdout'])
        self.assertEqual([('stderr', 'b')], [item for item in output if item[0] == 'stderr'])
        self.assertEqual(('exit', '0'), output[-1])

    def test_a_question_reaches_an_agent_installed_by_npm_whole(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shim = folder / 'agent.cmd'
        shim.write_text(SHIM, encoding='utf-8')
        shim.chmod(0o755)
        command = [str(shim), '第一行\n第二行 "引号" & 100% %PATH%', '--output-format', 'json']
        # A shim that starts something else is started as it is.
        self.assertEqual(command, resolve_cli_command(command))
        script = folder / 'node_modules' / '@agent' / 'cli.js'
        script.parent.mkdir(parents=True)
        script.write_text('console.log(JSON.stringify(process.argv.slice(2)))', encoding='utf-8')
        if shutil.which('node') is None:
            self.skipTest('Node.js is needed to run the agent')
        self.assertEqual([shutil.which('node'), str(script), *command[1:]], resolve_cli_command(command))
        output = lines(*command)
        self.assertEqual(('exit', '0'), output[-1])
        self.assertEqual(command[1:], json.loads(output[0][1]))


class Agent:
    """An agent whose old session is gone."""

    kind = 'codex'

    def __init__(self, error: str = GONE, before: tuple[SubagentEvent, ...] = (), raises: bool = False) -> None:
        self.error, self.before, self.raises = error, before, raises
        self.sessions: list[str | None] = []

    async def consult(self, _question, *, on_event, session_id=None, **_):
        self.sessions.append(session_id)
        if session_id is None:
            return ConsultResult(final_text='答案', session_id='new')
        for event in self.before:
            await on_event(event)
        if self.raises:
            raise RuntimeError(self.error)
        await on_event(SubagentEvent(kind='log', text=self.error))
        return ConsultResult(session_id=session_id, success=False, error='codex exited with code 1')


class Consulting(unittest.TestCase):
    def consult(self, agent) -> tuple[ConsultResult, list[SubagentEvent]]:
        seen: list[SubagentEvent] = []

        async def on_event(event):
            seen.append(event)

        return asyncio.run(consulting.consult_agent(agent, '问', on_event=on_event, session_id='old')), seen

    def test_a_lost_session_is_replaced_once(self):
        for error in (GONE, 'Error: thread/resume failed: no rollout found for thread id 0199',
                      "Client error '404 Not Found' for url 'http://127.0.0.1:9/session/old/message'"):
            for raises in (False, True):
                with self.subTest(error, raises=raises):
                    agent = Agent(error, raises=raises)
                    result, _ = self.consult(agent)
                    self.assertEqual(['old', None], agent.sessions)
                    self.assertEqual(('答案', 'new', True), (result.final_text, result.session_id, result.new_session))

    def test_another_failure_and_work_already_begun_are_not_repeated(self):
        for agent in (Agent('401 Unauthorized'), Agent('stream error: rate limit'),
                      Agent(before=(SubagentEvent(kind='tool', text='$ rm notes.txt'),))):
            with self.subTest(agent.error):
                result, _ = self.consult(agent)
                self.assertEqual(['old'], agent.sessions)
                self.assertFalse(result.success)

    def test_the_chat_goes_on_with_the_new_session(self):
        state = {'session_id': 'old'}
        remembered = mock.Mock()
        with (mock.patch('deeptutor.services.subagent.get_backend', lambda _kind: Agent()),
              mock.patch('deeptutor.services.subagent.sessions.remember_session', remembered)):
            reply = asyncio.run(ConsultSubagentTool().execute(question='问', _subagent={
                'kind': 'codex', 'name': '助手', 'budget': 3, 'state': state, 'session_key': 's::助手'}))
        self.assertTrue(reply.success)
        self.assertTrue(reply.content.startswith('答案'))
        self.assertIn('remembers nothing said before', reply.content)
        self.assertEqual('new', state['session_id'])
        self.assertEqual(('s::助手', 'new'), remembered.call_args.args)

    def test_growing_text_is_passed_on_in_steps_and_always_to_its_end(self):
        def text(value, row):
            return SubagentEvent(kind='text', text=value, meta={'merge_id': row})

        written = [text('字' * count, 'a') for count in range(1, 1001)]
        after = [SubagentEvent(kind='tool', text='$ ls'), text('甲', 'b'), text('甲乙', 'b')]

        class Writer:
            kind = 'claude_code'

            async def consult(self, _question, *, on_event, **_):
                for event in (*written, *after):
                    await on_event(event)
                return ConsultResult(final_text='完')

        with mock.patch.object(consulting, 'time', NS(monotonic=lambda: 7.0)):
            _, seen = self.consult(Writer())
        self.assertEqual([written[0], written[-1], *after], seen)

    def test_an_error_reported_as_the_result_is_not_an_answer(self):
        for event, error in (
            ({'subtype': 'success', 'result': 'API Error: 401'}, 'API Error: 401'),
            ({'subtype': 'error_during_execution', 'errors': [GONE]}, GONE),
        ):
            result = ConsultResult()
            asyncio.run(ClaudeCodeBackend()._handle_event(
                {'type': 'result', 'is_error': True, **event}, result, ['x'], {}, mock.AsyncMock()))
            self.assertEqual((False, error), (result.success, result.error))


if __name__ == '__main__':
    unittest.main()
