/** A runner outside the Host, as DeepTutor's will be: it claims work over HTTP
 * and reports with the number of its grant.
 *   node background_work_outside.mjs <address> <ms for each step> [<step to hang at>] */
import { randomUUID } from 'node:crypto';

const [, , address, ms, hang] = process.argv;
const boot = randomUUID();
const post = async (path, body) => {
  for (;;) {
    let response;
    try { response = await fetch(address + '/background-work' + path, { method: 'POST', body: JSON.stringify(body) }); }
    // The Host can be starting again. The number of the grant stays good.
    catch { await new Promise(resolve => setTimeout(resolve, 20)); continue; }
    const value = await response.json();
    if (!response.ok) throw Object.assign(new Error(value.code), value);
    return value;
  }
};
for (;;) {
  const { grant } = await post('/claim', { runner: 'reader', boot, kinds: ['read'], wait_ms: 500 });
  if (!grant) continue;
  const { id, number, input } = grant, call = (action, body = {}) => post(`/${id}/${action}`, { number, ...body });
  try {
    for (let next; next?.do !== 'over';) {
      next = await call('next');
      if (next.do === 'plan') await call('plan', { steps: Array.from({ length: input.pages }, (_, n) => ({ key: `${input.hash}/page-${n + 1}` })) });
      else if (next.do === 'step') {
        process.stdout.write(next.step.key + '\n');
        if (next.step.key.endsWith('/page-' + hang)) await new Promise(resolve => setTimeout(resolve, 1e9));
        await new Promise(resolve => setTimeout(resolve, Number(ms)));
        await call('done', { step: next.step.key, result: 'text of ' + next.step.key });
      } else {
        await (next.do === 'finish' ? call('finish', { opened: true, result: { pages: input.pages } }) : call('end'));
        next.do = 'over';
      }
    }
  } catch (cause) { if (!['WORK_NUMBER_OLD', 'WORK_ENDED'].includes(cause.code)) throw cause; }
}
