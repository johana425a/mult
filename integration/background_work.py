"""Does work of the one ledger inside the backend (ADR 0104).

The Harness Host decides what runs, in which order and what is left to do
(``integration/harness/background_work.mjs``). A module says what its steps are,
what one step does and how its result is opened::

    define_work('material-notes', Kind(steps=..., run=..., product=..., scope=...))
    work = await request_work(kind='material-notes', key=..., workspace=..., wanted_by=...)

Each piece of work has a thread and an event loop of its own, so nothing here
can hold up a conversation. While the Host cannot be reached, the request raises
:class:`HostAway`, and :func:`work_without_list` does the same steps at once.
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractContextManager, nullcontext, suppress
import contextvars
from dataclasses import dataclass, field
import logging
import ssl
import threading
import time
from typing import Any
import uuid

import httpx

from integration import awake
from integration.host_transport import _host_token, host_address, model_work
from integration.model_connection import host_models_enabled

log = logging.getLogger(__name__)

RUNNER = 'deeptutor'
ENDED = frozenset({'done', 'partial', 'failed', 'stopped'})
#: The Host answers a waiting call after 25 seconds at the latest.
_CLAIM_MS, _RENEW_MS, _ANSWER_SECONDS = 20_000, 10_000, 45.0
#: How long to wait before the Host is asked again after it was away.
_PAUSES = (0.5, 1.0, 2.0, 5.0)

Step = dict[str, Any]


class HostAway(ConnectionError):
    """Nobody keeps the ledger just now: the Host is starting, closing or gone."""


class WorkRefused(RuntimeError):
    """The ledger does not accept a call. ``code`` says why."""

    def __init__(self, code: str, message: str = ''):
        super().__init__(message or code)
        self.code = code


class StepFailed(RuntimeError):
    """A step knows itself whether it can succeed *later*, or would only fail again."""

    def __init__(self, cause: Exception, *, later: bool = False):
        super().__init__(str(cause) or type(cause).__name__)
        self.code, self.later = str(getattr(cause, 'code', None) or type(cause).__name__), later


class WorkEnded(RuntimeError):
    """Work that somebody waits for has ended, or waits itself, without a result."""

    def __init__(self, work: dict[str, Any]):
        reason = work['reason'] or {}
        super().__init__(reason.get('message') or reason.get('name') or work['state'])
        self.work, self.code = work, str(reason.get('name') or work['state'])


@dataclass
class Work:
    """One grant: what the steps of a piece of work get to see."""

    id: str
    key: str
    kind: str
    workspace: str
    input: dict[str, Any]
    #: What changes nothing about the result, such as whose model does the work.
    context: dict[str, Any] = field(default_factory=dict)
    #: Grows with every grant. Data that is written in place keeps it beside itself.
    number: int = 0
    priority: str = 'background'
    _results: dict[str, Any] = field(default_factory=dict)

    async def result(self, step: str) -> Any:
        """What an earlier step returned, also before the app was closed."""
        if not self.number:
            return self._results.get(step)
        return (await _surely(self, 'result', step=step))['result']

    async def progress(self, done: int, total: int, text: str = '') -> None:
        if self.number:
            with suppress(HostAway):  # Only for the screen; the next one follows.
                await self._tell('progress', done=done, total=total, text=text)

    async def may_write(self) -> None:
        """Raises once somebody else may be writing the same data, or the learner has stopped this."""
        if self.number and (await _surely(self, 'renew'))['stop']:
            raise WorkRefused('WORK_NUMBER_OLD')

    async def _tell(self, action: str, **body: Any) -> dict[str, Any]:
        return await _call('POST', f'/{self.id}/{action}', {'number': self.number, **body})


@dataclass(frozen=True)
class Kind:
    """How one kind of work is done."""

    #: The steps known so far as ``{'key', 'title', 'needs', 'effect', 'data'}``, finished ones too.
    steps: Callable[[Work], Awaitable[list[Step]]]
    #: One step. What it returns is kept as its result.
    run: Callable[[Step, Work], Awaitable[Any]]
    #: The finished result, opened, or ``None``.
    product: Callable[[Work], Awaitable[Any]]
    parallel: int = 1
    #: Whose workspace and which model it is done with. The work names both itself:
    #: after a restart there is no request that it could take them from.
    scope: Callable[[Work], AbstractContextManager[Any]] = lambda _work: nullcontext()


_kinds: dict[str, Kind] = {}
_boot = uuid.uuid4().hex
_guard = threading.Lock()
_thread: threading.Thread | None = None
#: How many grants of a piece of work have come to their end in this process.
_rounds: dict[str, int] = {}
#: Whoever waits looks this often without having been told.
_LOOK_SECONDS = 5.0


def define_work(name: str, kind: Kind) -> None:
    _kinds[name] = kind


# -- calls to the Host --------------------------------------------------------


async def _call(method: str, path: str, body: dict[str, Any] | None = None,
                params: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        token = _host_token()
        # Plain HTTP on the loopback interface; no certificates to load.
        async with httpx.AsyncClient(trust_env=False, timeout=_ANSWER_SECONDS,
                                     verify=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)) as client:
            response = await client.request(method, host_address() + '/background-work' + path,
                headers={'Authorization': 'Bearer ' + token}, json=body, params=params)
        answer = response.json()
    except Exception as exc:
        raise HostAway(type(exc).__name__) from exc
    if response.is_success:
        return answer
    error = answer.get('error') or {}
    if response.status_code in (401, 503) or error.get('code') == 'NOT_FOUND':
        raise HostAway(str(error.get('code')))
    raise WorkRefused(str(error.get('code')), str(error.get('message') or ''))


async def request_work(*, workspace: str, key: str, kind: str, wanted_by: str, title: str = '',
                       input: dict[str, Any] | None = None, context: dict[str, Any] | None = None,
                       targets: list[str] | None = None, priority: str = 'background', by: str = 'app', gone: bool = False) -> dict[str, Any]:
    """Ask for work and go on. The same key is the same work: a second request joins it.

    ``input`` and ``context`` are kept on disk as they are. They hold names and
    settings, never a key. Another ``input`` is a reason to do the work again,
    another ``context`` is not.
    """
    if not host_models_enabled():
        raise HostAway('the way as before')
    start_runner()
    return (await _call('POST', '', {'workspace': workspace, 'key': key, 'kind': kind, 'wanted_by': wanted_by,
        'title': title, 'input': input or {}, 'context': context or {}, 'targets': targets or [], 'priority': priority, 'by': by, 'gone': gone}))['work']


async def seen_work(work_id: str, workspace: str) -> dict[str, Any]:
    return (await _call('GET', f'/{work_id}', params={'workspace': workspace}))['work']


async def results_of(work_id: str, workspace: str) -> dict[str, Any]:
    """What the finished steps have returned, by their keys."""
    steps = (await _call('GET', f'/{work_id}/completed', params={'workspace': workspace}))['steps']
    return {step['key']: step['result'] for step in steps}


def needs_the_learner(work: dict[str, Any]) -> bool:
    """It waits, and nothing but the learner can change that."""
    reason = work['reason'] or {}
    return work['state'] == 'waiting' and (
        reason['code'] in ('question', 'unclear', 'storage')
        or reason['code'] == 'connection' and reason.get('again') == 'never')


async def ended_work(work: dict[str, Any]) -> dict[str, Any]:
    """Wait for the end. Raises :class:`WorkEnded` when it brings no result, or none
    before the learner does something. The work itself goes on when that is done."""
    async for work in views_of(work):
        if work['state'] in ('done', 'partial'):
            break
        if work['state'] in ENDED or needs_the_learner(work):
            raise WorkEnded(work)
    return work


async def views_of(work: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
    """The work as it is now, and again whenever that can have changed."""
    rounds = _rounds.get(work['id'], 0)
    while True:
        yield work
        # The runner is in this process, so the end is mostly heard of at once.
        until = time.monotonic() + _LOOK_SECONDS
        while _rounds.get(work['id'], 0) == rounds and time.monotonic() < until:
            await asyncio.sleep(0.05)
        rounds = _rounds.get(work['id'], 0)
        with suppress(HostAway):
            work = await seen_work(work['id'], work['workspace'])


async def leave_work(work_id: str, workspace: str, wanted_by: str) -> None:
    """One requester does not wait any more. The work goes on while others do."""
    await _call('POST', f'/{work_id}/leave', {'workspace': workspace, 'wanted_by': wanted_by})


async def work_of(workspace: str, wanted_by: str | None = None) -> list[dict[str, Any]]:
    """What this requester has asked for, or everybody, also what has ended, without the steps."""
    params = {'workspace': workspace, **({'wanted_by': wanted_by} if wanted_by else {})}
    return (await _call('GET', '', params=params))['work']


async def stop_work(work_id: str, workspace: str) -> None:
    await _call('POST', f'/{work_id}/stop', {'workspace': workspace})
    _rounds[work_id] = _rounds.get(work_id, 0) + 1  # Who waits looks at once.


async def settle_step(work: dict[str, Any], *, again: bool) -> None:
    """It broke off during a step with an effect outside: do that once more, or take it as done."""
    await _call('POST', f"/{work['id']}/answer", {'workspace': work['workspace'],
        'name': work['reason']['step'], 'answer': 'again' if again else 'done'})


async def stop_work_of(workspace: str, wanted_by: str) -> None:
    """The learner has stopped what this requester asked for."""
    for work in await work_of(workspace, wanted_by):
        await stop_work(work['id'], workspace)


async def forget_requester(workspace: str, wanted_by: str) -> None:
    """The draft, goal or conversation that asked is deleted."""
    await _call('POST', '/forget', {'workspace': workspace, 'wanted_by': wanted_by})


async def remove_target(target: str) -> None:
    """Call before data is deleted. When this returns, no work writes it any more."""
    await _call('POST', '/remove', {'target': target})


# -- the runner ---------------------------------------------------------------


def start_runner() -> None:
    """Take work from the ledger, also what an earlier run of the app has left."""
    global _thread
    with _guard:
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=lambda: awake.run(_take_work()),
                                       name='deepsteam-background-work', daemon=True)
            _thread.start()


async def _take_work() -> None:
    away = 0
    while True:
        try:
            grant = (await _call('POST', '/claim', {'runner': RUNNER, 'boot': _boot,
                'kinds': sorted(_kinds), 'wait_ms': _CLAIM_MS}))['grant']
            away = 0
        except (HostAway, WorkRefused) as exc:
            if not away and isinstance(exc, WorkRefused):
                log.warning('No background work can be taken: %s', exc.code)
            await asyncio.sleep(_PAUSES[min(away, len(_PAUSES) - 1)])
            away += 1
            continue
        if grant:
            work = Work(**{name: grant[name] for name in ('id', 'key', 'kind', 'workspace', 'input', 'context', 'number', 'priority')})
            threading.Thread(target=contextvars.Context().run, args=(awake.run, _do(work, _kinds[work.kind])),
                             name='deepsteam-work-' + work.kind, daemon=True).start()


async def _do(work: Work, kind: Kind) -> None:
    """All of one grant. It ends when the work is over, waits, or belongs to somebody else."""
    doing = asyncio.create_task(_steps(work, kind))
    alive = asyncio.create_task(_stay(work, doing))
    try:
        await doing
    except asyncio.CancelledError:
        pass  # Stopped. The steps have ended, and the ledger hears so below.
    except WorkRefused as exc:
        if exc.code == 'WORK_NUMBER_OLD':
            return  # Somebody else has it now, and ends it.
        log.warning('Background work was refused: %s', exc.code)
    except HostAway as exc:
        log.warning('Background work is handed out again, the Host gave no answer: %s', exc)
    except Exception as exc:
        log.exception('Background work broke off')
        await _quietly(work, 'failed', failure=_failure(exc))
    finally:
        alive.cancel()
    await _quietly(work, 'end')
    _rounds[work.id] = _rounds.get(work.id, 0) + 1


async def _stay(work: Work, doing: asyncio.Task[None]) -> None:
    """The sign of life, and the way by which a stop reaches a step at once."""
    while not doing.done():
        try:
            if (await work._tell('renew', wait_ms=_RENEW_MS))['stop']:
                doing.cancel()
                return
            await asyncio.sleep(0.2)
        except WorkRefused:
            doing.cancel()  # Another grant is out. Nothing may be written with this one.
            return
        except HostAway:
            await asyncio.sleep(_PAUSES[1])


async def _steps(work: Work, kind: Kind) -> None:
    running: set[asyncio.Task[None]] = set()
    try:
        with kind.scope(work):
            first = True
            while True:
                told = await _next(work, running)
                match told['do']:
                    case 'plan':
                        # The result can be there from before, when only the ledger was lost.
                        if first and not (await seen_work(work.id, work.workspace))['steps'] and (there := await _opened(kind, work)) is not None:
                            await work._tell('finish', opened=True, result=there)
                            return
                        first = False
                        await _plan(work, kind)
                    case 'step':
                        work.priority = told['priority']
                        running.add(asyncio.create_task(_one(told['step'], work, kind)))
                        if len(running) >= kind.parallel:
                            await _some(running)
                    case 'busy':
                        await _some(running)
                    case do:
                        await _all(running)
                        if do == 'finish':
                            there = await _opened(kind, work)
                            await _surely(work, 'finish', opened=there is not None, result=there)
                        return
    finally:
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)


async def _next(work: Work, running: set[asyncio.Task[None]]) -> dict[str, Any]:
    try:
        return await work._tell('next')
    except (HostAway, WorkRefused) as exc:
        # What it said may be lost, and with it a step. The grant ends in order,
        # and the ledger hands out what is left again.
        if isinstance(exc, WorkRefused) and exc.code != 'WORK_NOT_SAVED':
            raise
        return {'do': 'end'}


async def _plan(work: Work, kind: Kind) -> None:
    try:
        steps = await kind.steps(work)
    except HostAway:
        raise  # No fault of the work: what is left is handed out again, as after a step.
    except Exception as exc:
        await _surely(work, 'failed', failure=_failure(exc))
        return
    await work._tell('plan', steps=steps)


async def _one(step: Step, work: Work, kind: Kind) -> None:
    with model_work(work.id, work.priority) as asked:
        try:
            result = await kind.run(step, work)
        except (HostAway, WorkRefused):
            raise
        except Exception as exc:
            await _surely(work, 'failed', step=step['key'], failure={**_failure(exc), **asked.asked})
            return
    await _surely(work, 'done', step=step['key'], result=result)


async def _surely(work: Work, action: str, **body: Any) -> dict[str, Any]:
    """A result is not given up because the Host is just being started again."""
    away = 0
    while True:
        try:
            return await work._tell(action, **body)
        except HostAway:
            await asyncio.sleep(_PAUSES[min(away, len(_PAUSES) - 1)])
            away += 1
        except WorkRefused as exc:
            if exc.code != 'WORK_NOT_SAVED':
                raise
            return {}  # The ledger has noted that the disk did not take it.


async def _quietly(work: Work, action: str, **body: Any) -> None:
    with suppress(WorkRefused):  # The grant has ended already.
        await _surely(work, action, **body)


async def _some(running: set[asyncio.Task[None]]) -> None:
    done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
    running -= done
    for task in done:
        task.result()


async def _all(running: set[asyncio.Task[None]]) -> None:
    while running:
        await _some(running)


async def _opened(kind: Kind, work: Work) -> Any:
    try:
        return await kind.product(work)
    except HostAway:
        raise  # Nobody knows whether the result is there. "None" would have all of it made again.
    except Exception as exc:
        log.warning('The result of background work cannot be opened: %s', type(exc).__name__)
        return None


def _failure(exc: Exception) -> dict[str, Any]:
    """ADR 0101 names what a model says. Anything else is a fault in the work itself."""
    if isinstance(exc, StepFailed):
        return {'code': exc.code, 'message': str(exc)[:1000], 'again': 'later' if exc.later else 'never', 'scope': 'request'}
    from integration.model_failures import failure_details
    details = failure_details(exc)
    if details['code'] == 'model_execution_failed' and details['again'] == 'never':
        return {'code': getattr(exc, 'code', None) or type(exc).__name__, 'message': str(exc)[:1000]}
    return details


async def work_without_list(*, workspace: str, key: str, kind: str, input: dict[str, Any] | None = None,
                            context: dict[str, Any] | None = None, priority: str = 'background', **_rest: Any) -> Any:
    """The same steps at once and here, while there is no Host. Returns the opened result."""
    how, work = _kinds[kind], Work('direct', key, kind, workspace, input or {}, context or {}, priority=priority)
    with how.scope(work):
        ended: set[str] = set()
        while left := [step for step in await how.steps(work) if step['key'] not in ended]:
            for step in left:
                with model_work(f'{kind}:{key}', priority):
                    work._results[step['key']] = await how.run(step, work)
                ended.add(step['key'])
        return await how.product(work)
