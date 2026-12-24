/**
 * A tool that does not come back ends at its own limit (ADR-0036).
 *
 * The library lets a tool name a limit (`timeoutMs`) and leaves it to the
 * deployment to keep it. Nobody did: a search on a drive that had gone, or on a
 * whole disk, held the answer up for a quarter of an hour, and then the question
 * failed. Now the tool is stopped and the model reads why, so it can go another way.
 */
/** Milliseconds. A cold disk, a virus scan or a slow page may need them; the learner should not wait longer. */
export const SEARCH_LIMIT = 90_000, WEB_LIMIT = 120_000, WINDOW_LIMIT = 45_000;

const ADVICE = {
  glob: 'The folder is very large, or its drive answers slowly or not at all. Search one subfolder of it, or ask the user where the file is.',
  web_search: 'The search service did not answer. Try once more, or go on without it and say that nothing was looked up.',
  web_fetch: 'The page did not answer. Use another source, or say that this page was not read.',
};
ADVICE.grep = ADVICE.glob;
const WINDOW_ADVICE = 'The window does not answer: its program is busy, hangs, or shows a question of its own. What was sent may still take effect. Do not repeat it. List the windows, or ask the user to look at that window.';
const ofDesktop = name => name.startsWith('cua_driver_native__');

export function installToolTimeLimits(ctx) {
  ctx.on('tools/execute', async (exec, next) => {
    const limit = ctx.tools.get(exec.name, exec.agent)?.timeoutMs ?? (ofDesktop(exec.name) ? WINDOW_LIMIT : 0);
    if (!limit) return next();
    const upstream = exec.signal, over = new AbortController();
    const timer = setTimeout(() => over.abort(new Error(`${exec.name} did not come back within its time limit.`)), limit);
    exec.signal = upstream ? AbortSignal.any([upstream, over.signal]) : over.signal;
    try {
      const result = await next();
      // Stop was pressed, or the result came in the same moment.
      if (!over.signal.aborted || upstream?.aborted || !result.isError) return result;
      const message = `${exec.name} was stopped after ${Math.round(limit / 1000)} seconds without a result. ${ADVICE[exec.name] ?? (ofDesktop(exec.name) ? WINDOW_ADVICE : '')}`.trim();
      return { content: [{ type: 'text', text: `Error: ${message}` }], isError: true, error: { message, info: { name: 'ToolTimeoutError', code: 'TOOL_TIMEOUT' } } };
    } finally {
      clearTimeout(timer);
      exec.signal = upstream;
    }
  });
}
