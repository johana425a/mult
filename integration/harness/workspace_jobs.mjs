/** Job views owned by the local Harness process. Never expose a command,
 * credentials, output paths, or arbitrary command output in the global UI. */
import { randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { mkdir, rename, writeFile } from 'node:fs/promises';
import { dirname } from 'node:path';
import { managementError } from './workspace_management.mjs';

const active = status => status === 'running' || status === 'stopping';
const matches = (row, filters) => (!filters.session_id || row.session_id === filters.session_id)
  && (!filters.task_id || row.task_id === filters.task_id)
  && (!filters.run_id || row.run_id === filters.run_id);

// Only a few numeric progress formats are suitable for a cross-session list.
// Preserve the model's cursor: readAt is non-consuming, unlike jobs.read().
function progressPreview(registry, job) {
  const total = job.output?.total ?? 0;
  let tail = '';
  if (total) {
    try {
      const page = registry.readAt(job.id, Math.max(0, total - 2048), job.owner);
      tail = page.chunks.filter(item => item.channel !== 'log').map(item => item.text).join('').slice(-2048);
    } catch { /* Output is optional and may have been dropped during teardown. */ }
  }
  const lines = [job.progress, ...tail.split(/[\r\n]+/).reverse()];
  for (const line of lines) {
    if (typeof line !== 'string') continue;
    const value = line.trim();
    const percent = /^(?:(?:progress|进度)[:：]?\s*)?(\d{1,3}(?:\.\d{1,2})?)\s*%$/i.exec(value);
    if (percent && Number(percent[1]) <= 100) return percent[1] + '%';
    const count = /^(?:(?:progress|进度)[:：]?\s*)?(\d{1,8})\s*\/\s*(\d{1,8})$/i.exec(value);
    if (count && Number(count[1]) <= Number(count[2])) return count[1] + ' / ' + count[2];
    const tests = /^(\d{1,7}) (passed|failed|skipped|errors?)(?: in [0-9.]+s)?$/i.exec(value);
    if (tests) return tests[1] + ' ' + tests[2].toLowerCase();
  }
  return '';
}

// Rows kept across an app restart. Only the public, already-sanitised view is
// stored (never a command, output or path). Processes do not survive a
// restart, so a job that was still running is shown as stopped then.
const SAVED_FIELDS = ['id', 'job_id', 'workspace_id', 'session_id', 'task_id', 'run_id', 'is_child', 'kind',
  'label', 'started_at', 'finished_at', 'exit_code', 'preview', 'output_bytes', 'status'];
const SAVED_STATUSES = new Set(['running', 'stopping', 'completed', 'failed', 'killed']);
const savedIdentity = value => typeof value === 'string' && /^[A-Za-z0-9_.:-]{1,200}$/.test(value);
export const SAVED_JOB_LIMIT = 200;

function restoredRow(value) {
  if (!value || typeof value !== 'object' || !savedIdentity(value.id) || !savedIdentity(value.session_id)
      || !savedIdentity(value.workspace_id) || !SAVED_STATUSES.has(value.status)) return null;
  const row = Object.fromEntries(SAVED_FIELDS.filter(key => key in value).map(key => [key, value[key]]));
  for (const key of ['task_id', 'run_id', 'job_id']) if (row[key] != null && !savedIdentity(row[key])) row[key] = null;
  if (typeof row.label !== 'string') row.label = 'Background job';
  if (typeof row.preview !== 'string') row.preview = '';
  if (!Number.isInteger(row.exit_code)) row.exit_code = null;
  const wasActive = active(row.status);
  return { ...row, status: wasActive ? 'killed' : row.status, can_cancel: false, restored: true,
    ...(wasActive ? { interrupted: true, finished_at: row.finished_at ?? null } : {}) };
}

/** A small JSON file for the job list, written atomically and in order. */
export function fileJobStore(path) {
  let writing = Promise.resolve();
  return {
    load() {
      try { const data = JSON.parse(readFileSync(path, 'utf8')); return Array.isArray(data?.jobs) ? data.jobs : []; }
      catch { return []; }
    },
    save(rows) {
      const content = JSON.stringify({ schema: 1, jobs: rows });
      writing = writing.then(async () => {
        await mkdir(dirname(path), { recursive: true });
        const temp = path + '.' + randomUUID() + '.tmp';
        await writeFile(temp, content, 'utf8'); await rename(temp, path);
      }).catch(() => {}); // A lost history write never affects a running job.
      return writing;
    },
  };
}

function safeLabel(job) {
  if (job.kind !== 'pwsh') return 'Background job';
  const command = /^\s*(Get-ChildItem|Get-Content|Get-Item|Get-Process|Select-String|Copy-Item|Move-Item|New-Item|Set-Content|Remove-Item|python|node|npm|git|dotnet|pytest)(?:\.exe)?(?:\s|$)/i.exec(job.label ?? '');
  return command ? 'PowerShell · ' + command[1] : 'PowerShell';
}

export function createWorkspaceJobs(registry, resolveOrigin, { store = null, limit = SAVED_JOB_LIMIT } = {}) {
  // Upstream IDs (pwsh-1, ...) restart at one. A handle is unique to this
  // registration, so a stale Stop request cannot hit a replacement process.
  const records = new Map();
  // Jobs of earlier app runs: read-only history of their sessions.
  const earlier = new Map();
  let saved = [];
  try { saved = store?.load?.() ?? []; } catch { saved = []; } // history is optional
  for (const value of Array.isArray(saved) ? saved : []) {
    const row = restoredRow(value);
    if (row && !earlier.has(row.id)) earlier.set(row.id, row);
  }
  let saveQueued = false;
  function persist() {
    if (!store || saveQueued) return;
    saveQueued = true;
    queueMicrotask(() => {
      saveQueued = false;
      const live = [...records.values()].map(record => ({ ...record.row }));
      const rows = [...live, ...earlier.values()]
        .sort((a, b) => (b.finished_at ?? b.started_at ?? 0) - (a.finished_at ?? a.started_at ?? 0))
        .slice(0, limit)
        .map(row => Object.fromEntries(SAVED_FIELDS.filter(key => key in row).map(key => [key, row[key]])));
      store.save(rows);
    });
  }
  function update(record, job) {
    const row = record.row;
    const exit = job.kind === 'pwsh' && /^exit code:\s*(-?\d{1,12})(?:;|$)/i.exec(job.detail ?? '');
    row.exit_code = exit ? Number(exit[1]) : null;
    row.status = job.status === 'completed' && row.exit_code ? 'failed' : job.status;
    row.can_cancel = job.status === 'running';
    row.finished_at = job.finishedAt ?? null;
    row.output_bytes = job.output?.total ?? 0;
    if (active(job.status)) {
      record.dirty = true;
    } else {
      row.preview = exit ? 'Exit code ' + row.exit_code : progressPreview(registry, job);
      record.dirty = false;
      persist();
    }
  }
  registry.events.subscribe({ owners: 'scope' }, event => {
    if (event.type === 'output') {
      const record = records.get(event.id);
      if (record && active(record.row.status)) {
        record.row.output_bytes = event.total;
        record.dirty = true;
      }
      return;
    }
    const job = event.job;
    if (!job?.owner) return;
    if (event.type === 'registered') {
      const origin = resolveOrigin(job.owner);
      if (!origin) return;
      const row = {
        id: 'job-' + randomUUID(), job_id: /^pwsh-\d+$/.test(job.id) ? job.id : null,
        workspace_id: origin.workspace_id, session_id: origin.session_id,
        task_id: origin.task_id ?? null, run_id: origin.run_id ?? null,
        is_child: job.owner !== origin.session_id, kind: job.kind === 'pwsh' ? 'pwsh' : 'job',
        label: safeLabel(job), started_at: job.startedAt, preview: '',
      };
      records.set(job.id, { owner: job.owner, row });
      persist();
    }
    const record = records.get(job.id);
    if (!record || record.owner !== job.owner) return;
    // The upstream controller removes transient foreground commands. Real
    // background jobs remain queryable after their originating turn finishes.
    if (event.type === 'removed') { records.delete(job.id); persist(); }
    else update(record, job);
  });

  function snapshot(id, record) {
    if (record.dirty) {
      const job = registry.get(id, record.owner);
      record.row.preview = progressPreview(registry, job);
      record.dirty = false;
    }
    return { ...record.row };
  }
  function stop(id, record) {
    if (!record.row.can_cancel) return;
    try { registry.kill(id, record.owner, 'User requested a stop'); }
    catch { throw managementError('workspace_job_stop_failed', 409); }
  }
  // The SDK normally grants every turn of the same agent access to all its
  // jobs and also exposes the ownerless bucket. Keep that registry intact for
  // producers and the human UI, but give the model a narrower view: the jobs
  // its own agent started in this conversation (session), in any of its runs.
  // A follow-up question ("is the build done?") can then read a job an
  // earlier turn started. Recheck on every call.
  function sameSession(row, caller) {
    if (!caller || !row?.session_id) return false;
    const now = resolveOrigin(caller);
    // A scheduler wake is not a learner's turn and gets no job access.
    return Boolean(now && !now.aborted && !now.automatic && row.session_id === now.session_id
      && row.workspace_id === now.workspace_id);
  }
  function allowed(id, caller) {
    const record = records.get(id);
    return record?.owner === caller && sameSession(record?.row, caller);
  }
  function requireCurrent(id, caller) {
    if (!allowed(id, caller)) throw new Error('Job unavailable to this agent in this conversation. The user can manage it in Background jobs.');
  }
  // job_output with wait=true is a wait followed by a read. If another run of
  // the session started while it waited, the stale call must not consume
  // output that the newer run has not read yet.
  const waits = new Map();
  const runOf = caller => resolveOrigin(caller)?.run_id ?? null;
  const waitKey = (id, caller) => JSON.stringify([id, caller]);
  return {
    modelTools(plugin) {
      return { ...plugin, apply(ctx, config) {
        const jobs = ctx.jobs;
        // Quiet delivery uses agent.inject(). A job can settle after the last
        // step, while the host still owns the run, and leave its notice queued
        // for another turn. Check the admitted run again at inbox consumption.
        // Restored notices have no live registry binding and must also expire.
        const notices = new WeakMap();
        const isNotice = message => message.source?.kind === 'tool-jobs';
        ctx.on('agent/inbox/inserted', ({ agent, message }) => {
          if (!isNotice(message)) return;
          if (!notices.has(agent)) notices.set(agent, new Map());
          notices.get(agent).set(message.id, resolveOrigin(agent.id));
        });
        ctx.on('agent/inbox/discarded', ({ agent, message }) => notices.get(agent)?.delete(message.id));
        ctx.on('agent/pre-step', async ({ agent, messages }, next) => {
          if (!messages.some(isNotice)) return next();
          const pending = notices.get(agent);
          const step = await next();
          // A job that an earlier turn of this conversation started and that
          // finished meanwhile is reported to the current turn. A restored
          // notice (no live binding after a restart) still expires.
          const keep = message => !isNotice(message) || sameSession(pending?.get(message.id), agent.id);
          const result = step.kind === 'enter' ? { ...step, messages: step.messages.filter(keep) } : step;
          for (const message of messages) if (isNotice(message)) pending?.delete(message.id);
          return result;
        });
        const scoped = {
          attachController: name => jobs.attachController(name),
          list: caller => jobs.list(caller).filter(job => allowed(job.id, caller)),
          get(id, caller) { requireCurrent(id, caller); return jobs.get(id, caller); },
          read(id, caller) {
            requireCurrent(id, caller);
            const key = waitKey(id, caller), started = waits.get(key);
            waits.delete(key);
            if (started !== undefined && started !== runOf(caller))
              throw new Error('Job unavailable to this agent in this run. The current run can read its output.');
            return jobs.read(id, caller);
          },
          wait(id, timeout, caller, signal) {
            requireCurrent(id, caller);
            waits.set(waitKey(id, caller), runOf(caller));
            return jobs.wait(id, timeout, caller, signal);
          },
          kill(id, caller, reason) { requireCurrent(id, caller); return jobs.kill(id, caller, reason); },
          // Keep removal bookkeeping. Suppress an older job's completion
          // notice (which carries its label and a request to read its output).
          events: { subscribe: (filter, listener) => jobs.events.subscribe(filter, event => {
            if (event.type === 'removed' || (event.type === 'settled' && allowed(event.job.id, event.job.owner))) listener(event);
          }) },
        };
        return plugin.apply({ jobs: scoped, tools: ctx.tools, systemPrompt: ctx.systemPrompt,
          get: name => ctx.get(name), on: (...args) => ctx.on(...args) }, config);
      } };
    },
    list(filters = {}) {
      const jobs = [];
      for (const [id, record] of records) {
        if (matches(record.row, filters)) jobs.push(snapshot(id, record));
      }
      for (const row of earlier.values()) if (matches(row, filters)) jobs.push({ ...row });
      jobs.sort((a, b) => Number(active(b.status)) - Number(active(a.status))
        || (b.finished_at ?? b.started_at) - (a.finished_at ?? a.started_at));
      return { jobs, active_count: jobs.filter(job => active(job.status)).length };
    },
    hasActive(sessionId) {
      for (const { row } of records.values()) if (row.session_id === sessionId && active(row.status)) return true;
      return false;
    },
    cancel(handle, sessionId) {
      for (const [id, record] of records) {
        if (record.row.id !== handle || record.row.session_id !== sessionId) continue;
        stop(id, record);
        return { job: snapshot(id, record) };
      }
      // A job from an earlier app run has no process any more.
      const previous = earlier.get(handle);
      if (previous?.session_id === sessionId) return { job: { ...previous } };
      throw managementError('workspace_job_missing', 404);
    },
    stopMatching(filters) {
      if (!filters.session_id) throw managementError('workspace_session_unknown', 404);
      let failure;
      for (const [id, record] of records) {
        if (!matches(record.row, filters)) continue;
        try { stop(id, record); } catch (cause) { failure = cause; }
      }
      if (failure) throw failure;
    },
  };
}
