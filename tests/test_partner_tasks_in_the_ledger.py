"""A partner's due task holds up nobody and is delivered once (ADR 0104, cases 17 and 18)."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
import threading

import pytest

from deeptutor.services.cron import executor, partner_work, service
from integration import background_work as bg
from tests.test_background_work_runner import host, pytestmark  # noqa: F401


@pytest.fixture
def tasks(host, tmp_path, monkeypatch):  # noqa: F811
    class Tasks:
        delivered, gate, fails = [], None, 0

        def scheduler(self):
            self.cron = service.CronService(tmp_path / 'jobs.sqlite3', on_job=self.on_job)
            monkeypatch.setattr(service, '_service', self.cron)
            partner_work._asked.clear()  # As in a new process.
            return self.cron

        async def on_job(self, job):
            if job.owner.kind == 'chat':
                self.delivered.append(job.name)
                return 'ok', None
            return await executor.execute_job(job)

        def due(self, name, kind='partner', seconds=0):
            schedule = service.CronSchedule(kind='every', every_seconds=seconds) if seconds else service.CronSchedule(kind='at', at_ms=service._now_ms() + 60_000)
            job = self.cron.add_job(name=name, message=name, schedule=schedule, owner=service.CronOwner(kind=kind, partner_id=name))
            job.state.next_run_at_ms = service._now_ms() - 3_600_000
            self.cron.repository.upsert(service.asdict(job))
            return job

        async def until(self, *names):
            async with asyncio.timeout(20):
                while tuple(self.delivered) != names or any(job.state.next_run_at_ms < service._now_ms() for job in self.cron.list_jobs()):
                    await self.cron._tick()
                    await asyncio.sleep(0.05)
    tasks = Tasks()
    tasks.delivered = []

    async def deliver(job):
        if tasks.gate:
            await tasks.gate.wait()
        if tasks.fails:
            tasks.fails -= 1
            raise RuntimeError('partner not running')
        tasks.delivered.append(job.name)
    monkeypatch.setattr(executor, 'deliver_to_partner', deliver)
    monkeypatch.setattr(service, '_BUSY_RETRY_MS', 0)
    monkeypatch.setattr(service, '_RETRY_DELAYS_MS', (0, 0, 0))

    @contextmanager
    def here(_work):
        yield
    bg.define_work('partner-task', bg.Kind(partner_work._steps, partner_work._do, partner_work._product, scope=here))
    tasks.scheduler()
    return tasks


def run(story):
    return asyncio.run(asyncio.wait_for(story(), 60))


def test_a_partner_who_writes_for_long_holds_up_no_other_task(tasks):
    async def story():
        tasks.gate = asyncio.Event()
        tasks.due('long')
        await tasks.cron._tick()
        tasks.due('chat', 'chat')
        await tasks.cron._tick()
        assert tasks.delivered == ['chat'] and [job.name for job in tasks.cron.list_jobs()] == ['long']
        tasks.gate.set()
        await tasks.until('chat', 'long')
        assert tasks.cron.list_jobs() == []
    run(story)


def test_what_was_missed_while_the_app_was_closed_is_done_once(tasks):
    async def story():
        tasks.due('daily', seconds=600)
        tasks.scheduler()
        await tasks.until('daily')
        [job] = tasks.cron.list_jobs()
        assert job.state.next_run_at_ms > service._now_ms() and [one.status for one in job.state.run_history] == ['ok']
    run(story)


def test_a_failure_is_tried_again(tasks):
    async def story():
        tasks.fails = 2
        tasks.due('one')
        await tasks.until('one')
        assert tasks.cron.list_jobs() == []
    run(story)


@pytest.fixture
def runner_away(monkeypatch):
    """The runner of this process, left by an earlier test, takes no work until this is set.

    To the ledger it is a new run of the app: it would take the work from the run that a test plays.
    """
    back, call = threading.Event(), bg._call

    async def held(method, path, body=None, **options):
        while path == '/claim' and body['boot'] == bg._boot and not back.is_set():
            await asyncio.sleep(0.05)
        return await call(method, path, body, **options)
    monkeypatch.setattr(bg, '_call', held)
    yield back
    back.set()


# ``runner_away`` comes first: it has to hold before there is a Host to ask.
def test_what_was_being_sent_when_the_app_closed_is_not_sent_again(runner_away, tasks, monkeypatch):
    async def story():
        tasks.due('one')
        [job] = tasks.cron.list_jobs()
        # The process that had begun to send is gone, and nobody knows how far it came.
        work = await bg._call('POST', '', {'workspace': 'local-admin', 'key': f'{job.id}:{job.state.next_run_at_ms}', 'kind': 'partner-task', 'wanted_by': 'x', 'input': {},
                                           'targets': ['partner:one']})
        grant = (await bg._call('POST', '/claim', {'runner': bg.RUNNER, 'boot': 'an earlier run', 'kinds': ['partner-task'], 'wait_ms': 5000}))['grant']
        assert grant['id'] == work['work']['id']
        tell = bg.Work('', '', '', '', {}, number=grant['number'])
        tell.id = grant['id']
        await tell._tell('next')
        await tell._tell('plan', steps=[{'key': 'deliver', 'title': '', 'effect': True}])
        assert (await tell._tell('next'))['do'] == 'step'
        runner_away.set()
        bg.start_runner()  # The next run of the app takes over.
        kept = []
        real = service.CronService._run_job

        async def seen(self, one):
            await real(self, one)
            kept.extend(one.state.run_history)
        monkeypatch.setattr(service.CronService, '_run_job', seen)
        await tasks.until()
        assert tasks.delivered == [] and [record.status for record in kept] == ['unsure']
        # Asked once more, as after a crash before the schedule was saved.
        tasks.cron._jobs[job.id] = job
        partner_work._asked.clear()
        async with asyncio.timeout(20):
            while (told := await partner_work.deliver(job))[0] == 'busy':
                await asyncio.sleep(0.05)
        assert told == ('ok', None) and tasks.delivered == []
    run(story)


def test_without_a_ledger_it_is_delivered_as_before(tasks, monkeypatch):
    monkeypatch.setenv('DEEPSTEAM_HOST_MODELS', '0')

    async def story():
        tasks.due('one')
        await tasks.cron._tick()
        assert tasks.delivered == ['one'] and tasks.cron.list_jobs() == []
    run(story)
