"""Trusted native-learning client for the existing DeepSteam Harness Host.

Only source identities and model-selection references cross this boundary.
The host keeps its own durable session; no SDK/CLI or ambient .dsh is used.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import logging
import os
from pathlib import Path
from urllib.parse import urlencode
import httpx

from integration.harness_bridge import HarnessError, HarnessTransport, _internal_http_client

ROOT = Path(__file__).resolve().parents[1]
PORTAL = os.environ.get('DEEPSTEAM_PORTAL_ORIGIN', 'http://127.0.0.1:3791')
logger = logging.getLogger(__name__)
TERMINAL = frozenset({'completed', 'failed', 'cancelled', 'interrupted'})
# A Host task that reports no progress at all (no event, no status, run or
# live-response change) for this long is treated as stuck. Long tool runs keep
# publishing progress, so the limit is generous; both are configurable.
STALL_SECONDS_ENV = 'DEEPSTEAM_HARNESS_STALL_SECONDS'
CANCEL_SECONDS_ENV = 'DEEPSTEAM_HARNESS_CANCEL_SECONDS'
# A background job (a build, a test run, a long command) can keep a task
# busy without any new event. While one is active and unchanged the task is
# not stalled before this longer limit; any change to a job is progress.
JOB_STALL_SECONDS_ENV = 'DEEPSTEAM_HARNESS_JOB_STALL_SECONDS'
DEFAULT_STALL_SECONDS = 900.0
DEFAULT_CANCEL_SECONDS = 120.0
DEFAULT_JOB_STALL_SECONDS = 3600.0
# A new message in a conversation whose previous Host task was left running
# (its turn failed or its window disconnected) stops that task and is then
# admitted. This bounds the wait for the stopped task to settle.
BUSY_SECONDS_ENV = 'DEEPSTEAM_HARNESS_BUSY_SECONDS'
DEFAULT_BUSY_SECONDS = 20.0
# Longer than the portal needs to watch, replace and start a Host
# (harness_recovery.py).
ENSURE_HOST_SECONDS = 180
# How long an answer may wait to hear whether the Host holds the conversation
# itself. The summary that is written otherwise takes longer.
REMEMBERS_SECONDS = 10
# Statuses of a Host task that still occupies its conversation.
OCCUPYING = frozenset({'queued', 'running', 'awaiting_input', 'cancelling'})
# Asks the Host to end a task whose turn failed on the learning side as a
# resumable failure (execution_tasks.mjs TURN_FAILED_STOP), not as a Stop.
TURN_FAILED_STOP = 'turn_failed'


def _seconds_from_env(name, default):
    try:
        value = float(os.environ.get(name, '') or default)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def stall_limit_seconds():
    return _seconds_from_env(STALL_SECONDS_ENV, DEFAULT_STALL_SECONDS)


def cancel_limit_seconds():
    return _seconds_from_env(CANCEL_SECONDS_ENV, DEFAULT_CANCEL_SECONDS)


def job_stall_limit_seconds():
    return max(stall_limit_seconds(), _seconds_from_env(JOB_STALL_SECONDS_ENV, DEFAULT_JOB_STALL_SECONDS))


def busy_limit_seconds():
    return _seconds_from_env(BUSY_SECONDS_ENV, DEFAULT_BUSY_SECONDS)


def _transport_failure(exc):
    """The Host could not be reached; its task may be fine and is kept.

    A later poll, the in-turn retry or Continue reattaches to it, and a new
    message in the conversation stops it (see ``_release_conversation``).
    """
    status = getattr(exc, 'status', None)
    code = str(getattr(exc, 'code', '') or '').lower()
    return (isinstance(exc, HarnessError) and (code in {'execution_connection_interrupted', 'host_unavailable'}
            or isinstance(status, int) and (status >= 500 or status in {408, 429})))


def _digest(value):
    if not value:
        return None
    try:
        return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()
    except (TypeError, ValueError):
        return repr(value)


def _active_job_count(page):
    count = (page or {}).get('active_job_count')
    return count if type(count) is int and count > 0 else 0


def _progress_marker(task, after, live, jobs=None):
    """Everything whose change proves the Host task is still moving.

    Background jobs count: a job that starts, writes output or settles changes
    its record, so a task waiting on a long command is not mistaken for stuck.
    """
    return (task.get('status'), task.get('run_id'), task.get('updated_at'), after, _digest(live),
            _digest(jobs))
_pending_stops = set()
_turn_binding = ContextVar('harness_turn_binding', default=None)


@contextmanager
def bind_teaching_model(config, selection, snapshot, workspace_access=None):
    """Carry the admitted model and access scope through a teaching callback."""
    token = _turn_binding.set((config, selection, snapshot, workspace_access))
    try:
        yield
    finally:
        _turn_binding.reset(token)


def selection_for_config(config=None, *, snapshot=None):
    """Match the frozen current model to an allowed catalog reference, never a key."""
    from deeptutor.services.llm.config import get_llm_config
    from deeptutor.services.model_selection.runtime import resolve_model_selection, resolved_model_snapshot
    from deeptutor.services.config import get_model_catalog_service
    from deeptutor.services.model_selection.llm import list_llm_options
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.multi_user.model_access import allowed_llm_options

    config = config or get_llm_config()
    target = snapshot or resolved_model_snapshot(config)
    options = (list_llm_options(get_model_catalog_service().load()) if get_current_user().is_admin else allowed_llm_options())
    matches = []
    for option in options.get('options', []):
        selection = {key: option[key] for key in ('profile_id', 'model_id')}
        if config.reasoning_effort:
            selection['reasoning_effort'] = config.reasoning_effort
        try:
            candidate, concrete, public = resolve_model_selection(selection)
        except (ValueError, KeyError, PermissionError):
            continue
        if public.get('configuration_revision') == target.get('configuration_revision'):
            matches.append((concrete, candidate.api_key == config.api_key))
    # Legacy direct callers can lack a catalog reference. A public revision
    # deliberately omits credentials, so it cannot disambiguate two accounts.
    if len(matches) == 1:
        return matches[0][0]
    exact = [selection for selection, same_key in matches if same_key]
    if len(exact) == 1:
        return exact[0]
    raise HarnessError('model_configuration_changed', 'Select the model for this task again to continue.')


# Exact phrases only: an ordinary question that merely contains "continue"
# must start a new task. The chat's Continue action sends the first entry of
# its language (web/lib/learner-failure.ts CONTINUE_COMMAND).
_RESUME_PHRASES = frozenset({
    'continue', 'resume', 'continue the task', 'resume the task', 'keep going', 'go on',
    '继续', '恢复', '继续上次任务', '恢复任务', '继续任务', '继续执行', '接着做', '接着来',
    '繼續', '恢復', '繼續任務',
    '続ける', '続けて', '続けてください', '続き', '続きを', '続きをお願いします', '再開', '再開して',
    '続行', '続行して', 'つづける', 'つづけて',
})


def _resume_command(text):
    if not isinstance(text, str):
        return False
    return text.strip().lower().rstrip('.。!！?？ 　') in _RESUME_PHRASES


def _model_changed(task, selection, expected_model):
    previous = task.get('llm_selection') or {}
    resolved = task.get('resolved_model') or {}
    return bool(selection and previous and any(selection.get(key) != previous.get(key)
            for key in ('profile_id', 'model_id'))
            or expected_model and resolved.get('configuration_revision')
            and expected_model.get('configuration_revision') != resolved['configuration_revision'])


def _verify_recovery(task, selection, expected_model):
    if _model_changed(task, selection, expected_model):
        raise HarnessError('model_configuration_changed',
            'The unfinished task uses a different model or account. Select its original model to resume it.')


class ExecutionClient:
    def __init__(self, transport=None):
        self.transport = transport or HarnessTransport(ROOT)

    async def request(self, method, path, body=None):
        # Every mutation has an idempotency key or an idempotent operation. A
        # reconnect polls the same task instead of starting another execution.
        for attempt in range(4):
            try:
                async with _internal_http_client(timeout=120) as client:
                    response = await client.request(method, PORTAL + '/api/harness/internal/execution-tasks' + path,
                        headers={'Authorization': 'Bearer ' + self.transport.token()}, json=body)
                if response.status_code not in {502, 503, 504} or attempt == 3:
                    break
            except httpx.TransportError:
                if attempt == 3:
                    raise HarnessError('execution_connection_interrupted', 'Task progress is saved. Continue when the connection is restored.', 503) from None
            await asyncio.sleep(min(2, .25 * 2 ** attempt))
        if response.status_code >= 400:
            try:
                data = response.json()
                detail = (data.get('error') or data.get('detail') or {}) if isinstance(data, dict) else {}
            except ValueError:
                detail = {}
            if not isinstance(detail, dict):
                detail = {'message': str(detail)}
            raise HarnessError(detail.get('code', 'execution_connection_interrupted'),
                detail.get('message', 'The task connection was interrupted. Saved progress can be resumed.'), response.status_code)
        try:
            value = response.json()
            if isinstance(value, dict):
                return value
        except ValueError:
            pass
        raise HarnessError('execution_connection_interrupted',
            'The task service returned an invalid response. Reconnect to see its saved progress.', 503)

    async def ensure_host(self):
        """Ask the portal to bring the Host back if its process ended."""
        try:
            async with _internal_http_client(timeout=ENSURE_HOST_SECONDS) as client:
                response = await client.post(PORTAL + '/api/harness/internal/host/ensure',
                    headers={'Authorization': 'Bearer ' + self.transport.token()})
            return response.status_code == 200 and response.json().get('healthy') is True
        except (httpx.HTTPError, HarnessError, ValueError, AttributeError):
            return False

    async def remembers(self, **question):
        """Whether the session that the next question goes on with holds the whole conversation.

        A Host that is away or too busy to say so counts as no.
        """
        try:
            answer = await self.transport.host('POST', '/execution-tasks/remembers', question, timeout=REMEMBERS_SECONDS)
        except HarnessError as exc:
            logger.info('The Host did not say whether it holds the conversation (%s).', exc.code)
            return False
        return answer.get('remembers') is True

    async def _request_stop(self, owner, source, key, run_id=None):
        try:
            await self.request('POST', '/cancel-admission',
                               {'owner': owner, 'source': source, 'task_key': key,
                                **({'run_id': run_id} if run_id else {})})
        except Exception:
            # Never convert the user's cancellation into a provider failure.
            logger.warning('Could not confirm Harness cancellation with the local service.')

    async def _stop_failed(self, owner, task_id, run_id):
        """End a task whose turn failed here as resumable, never as a Stop."""
        try:
            await self.request('POST', '/' + task_id + '/cancel', {'owner': owner, 'interaction': {
                'stop_reason': TURN_FAILED_STOP, **({'run_id': run_id} if run_id else {})}})
        except Exception:
            logger.warning('Could not end the failed Harness task %s; a new message will release it.', task_id)

    async def _release_conversation(self, payload, stopped):
        """Stop Host tasks left running in this conversation by an earlier turn.

        DeepTutor runs one turn per conversation, so when a new turn is
        admitted any other task still occupying the conversation belongs to a
        turn that already ended (it failed, or its window disconnected).
        """
        owner = payload['owner']
        listed = await self.request('GET', '?' + urlencode({'owner': owner}))
        for item in listed.get('tasks', []):
            if (item.get('owner') == owner and item.get('conversation_id') == payload.get('conversation_id')
                    and item.get('surface') == payload.get('surface')
                    and item.get('native_workspace_id') == payload.get('native_workspace_id')
                    and item.get('status') in OCCUPYING and item.get('status') != 'cancelling'
                    and item.get('id') not in stopped):
                stopped.add(item['id'])
                logger.info('Stopping Harness task %s left running in the conversation before a new message.', item['id'])
                try:
                    await self.request('POST', '/' + item['id'] + '/cancel', {'owner': owner})
                except HarnessError as exc:
                    logger.warning('Could not stop the earlier Harness task %s (%s).', item['id'], exc.code)

    async def _admit(self, payload):
        try:
            return await self.request('POST', '', payload)
        except HarnessError as exc:
            if (exc.code != 'execution_conversation_busy' or not payload.get('conversation_id')
                    or payload.get('parent_task_id') or payload.get('continuation_task_id')):
                raise
        loop = asyncio.get_running_loop()
        deadline = loop.time() + busy_limit_seconds()
        stopped = set()
        while True:
            try:
                await self._release_conversation(payload, stopped)
            except HarnessError as exc:
                logger.warning('Could not list Harness tasks to release the conversation (%s).', exc.code)
            try:
                return await self.request('POST', '', payload)
            except HarnessError as exc:
                if exc.code != 'execution_conversation_busy':
                    raise
                if loop.time() >= deadline:
                    raise HarnessError('execution_conversation_busy',
                        'The previous answer in this conversation is still finishing. Your message is kept; send it again in a moment.',
                        409) from None
            await asyncio.sleep(.5)

    async def _wait_for_question(self, task, owner, after, question, on_question, check_run):
        """Race native input against settlement of this exact card in another view."""
        path = '/' + task['id'] + '?' + urlencode({'owner': owner, 'after_seq': after})

        async def watch():
            while True:
                await asyncio.sleep(.5)
                try:
                    page = await self.request('GET', path)
                except HarnessError as exc:
                    # A failed status read cannot settle a card. The local
                    # reply remains usable even during a slow/retrying GET.
                    if exc.status in {408, 429} or exc.status >= 500:
                        continue
                    raise
                current = page['task']
                check_run(current)
                if current['status'] in TERMINAL:
                    return page
                # Host omits capabilities if its snapshot crossed a change
                # of state. Only a complete, same-run list proves absence.
                if current.get('run_id') != task.get('run_id'):
                    continue
                pending = (page.get('capabilities') or {}).get('pending_questions')
                if (isinstance(pending, list)
                        and all(isinstance(item, dict) and item.get('id')
                                and item['id'] != question['id'] for item in pending)):
                    return page

        reply = asyncio.ensure_future(on_question(question))
        watcher = asyncio.create_task(watch())
        settled = False
        try:
            done, _ = await asyncio.wait((reply, watcher), return_when=asyncio.FIRST_COMPLETED)
            if watcher in done:
                page = watcher.result()
                settled = True
                return None, page
            return reply.result(), None
        finally:
            # Release the native dispatch lock and restore its reply queue
            # before showing any subsequent card. Never synthesize an answer.
            if not reply.done():
                reply.cancel('harness_question_settled' if settled else None)
            watcher.cancel()
            cleanup = asyncio.gather(reply, watcher, return_exceptions=True)
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                # A simultaneous Stop must not cancel the waiter's finally
                # a second time while it restores the turn in the database.
                await cleanup
                raise

    async def execute(self, *, text, workspace_id, source, task_key, llm_selection=None,
                      owner=None, on_event=None, source_references=None, parent_task_id=None, continuation_task_id=None,
                      conversation_id=None, surface=None, interaction=None, on_live=None,
                      expected_model=None, on_question=None, on_task=None, resume=None, workspace_access=None):
        if owner is None:
            from deeptutor.multi_user.context import get_current_user
            owner = get_current_user().id
        if workspace_access is not None:
            if workspace_access not in ('workspace', 'full'):
                raise HarnessError('workspace_access_invalid', 'Choose Workspace only or Full computer access.', 422)
            # Reconnect endpoints receive only the interaction object. Carry
            # the current turn limit there as well as on first admission.
            if interaction is not None:
                interaction = {**interaction, 'workspace_access': workspace_access}
        payload = {'owner': owner, 'native_workspace_id': workspace_id, 'source': source,
                   **({'workspace_access': workspace_access} if workspace_access is not None else {}),
                   'task_key': task_key, 'text': text, 'llm_selection': llm_selection,
                   'source_references': source_references or [], 'parent_task_id': parent_task_id,
                   'continuation_task_id': continuation_task_id, 'conversation_id': conversation_id,
                   'surface': surface, 'interaction': interaction, 'expected_model': expected_model}
        admission_key = run_id = task_id = None
        try:
            recovery = None
            # The Host already provides idempotence for a repeated admission
            # key. A new turn with identical prose can have different sources,
            # controls or model. Only an explicit continuation may adopt it.
            if conversation_id and surface and (resume if resume is not None else _resume_command(text)):
                saved = await self.request('GET', '?' + urlencode({'owner': owner}))
                previous = [item for item in saved.get('tasks', []) if item.get('surface') == surface
                    and item.get('source') == source and item.get('owner') == owner
                    and item.get('conversation_id') == conversation_id and item.get('native_workspace_id') == workspace_id]
                candidate = previous[-1] if previous else None
                branch = interaction.get('native_branch') if interaction else None
                if branch is not None and candidate:
                    # "Continue" on an edited branch must not resume a task
                    # that is visible only on a sibling branch.
                    old = (candidate.get('resume_binding') or {}).get('native_branch') or {}
                    # The first rebind can succeed even if the native client
                    # loses its receipt. Retry only that exact continuation
                    # or a child of the Host's current, verified tip.
                    direct_child = (old.get('turn') == branch.get('parent_turn')
                                    and old.get('path') == branch.get('parent_path')
                                    and not branch.get('regenerate'))
                    if not (old.get('turn') and old.get('path') and (direct_child or old == branch)):
                        candidate = None
                # A failed task is resumable too: its session keeps every tool
                # result, so Continue finishes it instead of starting over.
                # A task never changes its model. After a used-up quota or a
                # refused key the learner picks another model or corrects the
                # settings, and Continue must work then too: it starts a task
                # of its own, which reads the conversation up to the break.
                status = candidate.get('status') if candidate else None
                if status in {'interrupted', 'failed'} and _model_changed(candidate, llm_selection, expected_model):
                    status = None
                if status in {'queued', 'running', 'awaiting_input', 'interrupted', 'failed'}:
                    _verify_recovery(candidate, llm_selection, expected_model)
                    recovery = candidate
            admission_key = recovery['task_key'] if recovery else task_key
            accepted = {'task': recovery, 'reused': True} if recovery else await self._admit(payload)
            task = accepted['task']; task_id = task['id']; after = -1
            run_id = task.get('run_id')

            def check_run(current):
                nonlocal admission_key, run_id
                # Queued admissions have no run yet. Once one is known, even
                # a return to queued means the Host has replaced this run.
                if current.get('id') != task_id or (run_id and current.get('run_id') != run_id):
                    # A simultaneous Stop during card cleanup must not cancel
                    # the successor through the shared task key.
                    admission_key = None
                    raise HarnessError('execution_run_changed',
                        'This task has restarted. Reopen it to see the current progress.')
                run_id = current.get('run_id')
                if current['status'] in TERMINAL:
                    admission_key = None

            if accepted.get('reused') and interaction and task['status'] not in {'completed', 'cancelled', 'cancelling'}:
                _verify_recovery(task, llm_selection, expected_model)
                action = 'resume' if task['status'] in {'interrupted', 'failed'} else 'rebind'
                if action == 'resume':
                    # Only an explicit resume authorizes a new run. A rebind
                    # changes the teaching callback on the existing run.
                    run_id = None
                task = (await self.request('POST', '/' + task_id + '/' + action,
                    {'owner': owner, 'interaction': interaction}))['task']
            check_run(task)
            if on_task:
                on_task(task)
            answered = set()
            observed = None
            loop = asyncio.get_running_loop()
            progress_marker, progress_at = None, loop.time()
            while True:
                # A watcher never advances this cursor. Consume its complete
                # settlement page here, including events delivered with it.
                value, observed = observed, None
                if value is None:
                    value = await self.request('GET', '/' + task_id + '?' + urlencode({'owner': owner, 'after_seq': after}))
                task = value['task']
                check_run(task)
                if on_task:
                    on_task(task)
                # A retried poll can overlap a delivered page. Account for
                # each model response and present each attachment only once.
                for event in value.get('events', []):
                    seq = event.get('seq')
                    if isinstance(seq, int):
                        if seq <= after:
                            continue
                        after = seq
                    if on_event:
                        await on_event(event)
                if on_live and value.get('live_response'):
                    await on_live(value['live_response'])
                after = max(after, value.get('next_seq', after))
                if task['status'] in TERMINAL:
                    return task
                marker = _progress_marker(task, after, value.get('live_response'), value.get('jobs'))
                if marker != progress_marker:
                    progress_marker, progress_at = marker, loop.time()
                elif task['status'] != 'awaiting_input' and not (value.get('capabilities') or {}).get('pending_questions'):
                    if task['status'] == 'cancelling':
                        limit = cancel_limit_seconds()
                    elif _active_job_count(value):
                        limit = job_stall_limit_seconds()
                    else:
                        limit = stall_limit_seconds()
                    if loop.time() - progress_at >= limit:
                        logger.warning('Harness task %s made no progress for %.0fs (status=%s); ending the turn.',
                                       task_id, limit, task['status'])
                        if admission_key is not None:
                            # End it as a resumable failure: Continue picks up
                            # its saved progress instead of starting over.
                            stop = asyncio.create_task(self._stop_failed(owner, task_id, run_id))
                            _pending_stops.add(stop)
                            stop.add_done_callback(_pending_stops.discard)
                            try:
                                await asyncio.wait_for(asyncio.shield(stop), timeout=3)
                            except asyncio.TimeoutError:
                                pass
                            admission_key = None
                        raise HarnessError('execution_task_stalled',
                            'The task stopped responding. Your question is saved; retry to continue.', 504)
                pending = (value.get('capabilities') or {}).get('pending_questions') or []
                if task['status'] != 'cancelling' and (task['status'] == 'awaiting_input' or pending):
                    if on_question:
                        for question in pending:
                            if question['id'] in answered:
                                continue
                            reply, observed = await self._wait_for_question(
                                task, owner, after, question, on_question, check_run)
                            if observed is not None:
                                answered.add(question['id'])
                                break  # the other cards in this old page may have changed too
                            try:
                                await self.request('POST', '/' + task_id + '/answer', {
                                    **reply, 'owner': owner, 'question_id': question['id'],
                                    **({'run_id': run_id} if run_id else {})})
                            except HarnessError as exc:
                                # A successful answer whose HTTP reply was lost
                                # is already settled when the delivery retries.
                                if exc.code.lower() not in {'question_stale', 'question_no_longer_pending'}:
                                    raise
                            answered.add(question['id'])
                            # A submission or a stale receipt can invalidate
                            # every sibling in this snapshot. Read it again.
                            break
                        if observed is None:
                            await asyncio.sleep(.1)
                        # Time spent waiting for the learner is not a stall.
                        progress_marker = None
                        continue
                    # Release this native tool invocation so the user can see
                    # and answer the actual Host question. The owned task and
                    # its foreground question remain live; no cancellation or
                    # second task is created by returning this intermediate state.
                    return {**task, 'status': 'awaiting_input',
                        'capabilities': value.get('capabilities') or {},
                        'session_id': task.get('session_id') or value.get('session_id_link'),
                        'recovery': 'answer_the_existing_question_in_the_linked_session'}
                await asyncio.sleep(.25)
        except asyncio.CancelledError:
            # The server may have accepted POST before cancellation hid its
            # response. Persist intent using the same admission key in either case.
            if admission_key is not None:
                stop = asyncio.create_task(self._request_stop(owner, source, admission_key, run_id))
                _pending_stops.add(stop)
                stop.add_done_callback(_pending_stops.discard)
                # Give a healthy Host time to settle before a quick next send.
                # A temporarily offline Host must not block the UI for minutes.
                try:
                    await asyncio.wait_for(asyncio.shield(stop), timeout=3)
                except asyncio.TimeoutError:
                    pass
            raise
        except Exception as exc:
            # Every other non-success exit: the Host task must not keep the
            # conversation occupied behind a turn that already ended. If the
            # Host merely could not be reached, keep (detach) its task so a
            # retry or Continue reattaches; otherwise end it as a resumable
            # failure. ``admission_key`` is None once the task is terminal,
            # was replaced by another run, or was already stopped (stall).
            if task_id is not None and admission_key is not None and not _transport_failure(exc):
                stop = asyncio.create_task(self._stop_failed(owner, task_id, run_id))
                _pending_stops.add(stop)
                stop.add_done_callback(_pending_stops.discard)
                try:
                    await asyncio.wait_for(asyncio.shield(stop), timeout=3)
                except asyncio.TimeoutError:
                    pass
                except asyncio.CancelledError:
                    # The learner pressed Stop while the failure stop was in
                    # flight. Their Stop wins: send it (the Host turns the
                    # failure stop into a cancel), so a later "Continue" never
                    # resumes a task the learner stopped. Bounded and shielded
                    # like the ordinary Stop above.
                    user_stop = asyncio.create_task(self._request_stop(owner, source, admission_key, run_id))
                    _pending_stops.add(user_stop)
                    user_stop.add_done_callback(_pending_stops.discard)
                    try:
                        await asyncio.wait_for(asyncio.shield(user_stop), timeout=3)
                    except (asyncio.TimeoutError, asyncio.CancelledError):
                        pass
                    raise
            raise


def stable_task_key(session_id, turn_id, text):
    return hashlib.sha256(json.dumps([session_id, turn_id, text], ensure_ascii=False).encode()).hexdigest()


async def execute_native_task(text, *, workspace_id=None, source='learning', task_key=None,
                              model_config=None, source_references=None, on_event=None, continuation_task_id=None):
    from deeptutor.services.workspace import get_content_workspace_service
    from deeptutor.services.workspace.context import current_workspace_id
    from deeptutor.services.llm.config import get_scoped_llm_config
    from deeptutor.services.model_selection.runtime import resolve_model_selection, resolved_model_snapshot
    service = get_content_workspace_service()
    current = workspace_id or current_workspace_id()
    binding = service.binding_by_id(current) if current else service.general_binding()
    # Access check remains tied to the authenticated native user.
    service._assert_allowed_root(binding.root)
    config = model_config or get_scoped_llm_config()
    frozen = _turn_binding.get()
    if frozen and (config is None or config is frozen[0]):
        _, selection, snapshot, _ = frozen
    elif config is None:
        _, selection, snapshot = resolve_model_selection()
    else:
        snapshot = resolved_model_snapshot(config)
        selection = selection_for_config(config, snapshot=snapshot)
    return await ExecutionClient().execute(text=text, workspace_id=binding.workspace_id,
        source=source, task_key=task_key or stable_task_key(binding.workspace_id, source, text),
        llm_selection=selection, expected_model=snapshot, source_references=source_references, on_event=on_event,
        continuation_task_id=continuation_task_id, workspace_access=frozen[3] if frozen else None)
