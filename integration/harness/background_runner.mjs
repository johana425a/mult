/** Does work of the ledger inside the Host (ADR 0104).
 *
 * A module says what its steps are, what one step does, and how its result is
 * opened. Order, stops, waiting and saving are the ledger's; a runner in
 * another process makes the same calls over background_work_http.mjs.
 *
 *   steps(context)        the steps known so far, the finished ones too
 *   run(step, context)    one step; its return value is kept as the result
 *   product(context)      the finished result, opened, or null
 *   parallel              steps of one work at the same time, 1 if not given */
export function defineWork(ledger, kind, { steps, run, product, parallel = 1 }) {
  ledger.define(kind, grant => runWork(ledger, { steps, run, product, parallel }, grant));
}

const numberIsOld = cause => cause?.code === 'WORK_NUMBER_OLD';

async function runWork(ledger, { steps, run, product, parallel }, { id, number, workspace, input, context: around, signal }) {
  /** Nothing here comes from "the current user": the work names its workspace. */
  const context = step => ({
    workspace, input, around, signal, number,
    result: key => ledger.result(id, key),
    ...(step ? {
      ask: (name, request, options = {}) => ledger.ask(id, number, { ...options, step: step.key, name, request }),
      write: fn => ledger.write(id, number, fn),
      need: spec => ledger.need(id, number, spec),
      question: (name, question) => ledger.question(id, number, name, question),
      progress: state => ledger.progress(id, number, state),
    } : {}),
  });
  const running = new Set();
  let gone = false;
  async function oneStep(step) {
    try { await ledger.done(id, number, step.key, await run(step, context(step))); }
    catch (cause) {
      if (numberIsOld(cause)) { gone = true; return; }
      await ledger.failed(id, number, { step: step.key, failure: cause }).catch(second => { if (numberIsOld(second)) gone = true; });
    }
  }
  const opened = async () => { try { return await product(context()); } catch { return null; } };
  async function planned() {
    try { await ledger.plan(id, number, await steps(context())); }
    catch (cause) {
      if (numberIsOld(cause)) throw cause;
      await ledger.failed(id, number, { failure: cause });
    }
  }
  try {
    let first = true;
    while (!gone) {
      const next = await ledger.next(id, number).catch(cause => { if (cause.code === 'WORK_NOT_SAVED') return { do: 'end' }; throw cause; });
      if (next.do === 'plan') {
        // The result can be there from before, when only the ledger was lost.
        if (first && !ledger.get(id).steps.length) {
          const there = await opened();
          if (there != null) { await ledger.finish(id, number, { opened: true, result: there }); return; }
        }
        first = false;
        await planned();
      } else if (next.do === 'step') {
        const job = oneStep(next.step).finally(() => running.delete(job));
        running.add(job);
        if (running.size >= parallel) await Promise.race(running);
      } else if (next.do === 'busy') await Promise.race(running);
      else {
        await Promise.all(running);
        if (gone) return;
        if (next.do === 'end') { await ledger.end(id, number); return; }
        const there = await opened();
        await ledger.finish(id, number, { opened: there != null, result: there ?? null });
        return;
      }
    }
  } catch (cause) {
    await Promise.allSettled(running);
    if (numberIsOld(cause)) return;
    await ledger.failed(id, number, { failure: cause }).catch(() => {});
    await ledger.end(id, number).catch(() => {});
  }
}
