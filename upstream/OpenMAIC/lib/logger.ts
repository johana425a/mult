const LOG_LEVELS = { debug: 0, info: 1, warn: 2, error: 3 } as const;
type LogLevel = keyof typeof LOG_LEVELS;

// Competition integration: never render an active BYOK secret in upstream logs.
const transientSecrets = new Map<string, number>();
export function registerTransientLogSecrets(values: Array<string | undefined>): () => void {
  const secrets = values.filter((value): value is string => Boolean(value));
  for (const value of secrets) transientSecrets.set(value, (transientSecrets.get(value) ?? 0) + 1);
  return () => {
    for (const value of secrets) {
      const remaining = (transientSecrets.get(value) ?? 1) - 1;
      if (remaining > 0) transientSecrets.set(value, remaining);
      else transientSecrets.delete(value);
    }
  };
}

function getMinLevel(): LogLevel {
  const env = (process.env.LOG_LEVEL ?? 'info').toLowerCase();
  return env in LOG_LEVELS ? (env as LogLevel) : 'info';
}

function isJsonFormat(): boolean {
  return process.env.LOG_FORMAT === 'json';
}

function formatLine(level: LogLevel, tag: string, args: unknown[]): string {
  const timestamp = new Date().toISOString();
  const upperLevel = level.toUpperCase();
  let msg = args
    .map((a) =>
      a instanceof Error ? (a.stack ?? a.message) : typeof a === 'string' ? a : JSON.stringify(a),
    )
    .join(' ');
  for (const secret of transientSecrets.keys()) msg = msg.split(secret).join('[REDACTED]');

  if (isJsonFormat()) {
    return JSON.stringify({ timestamp, level: upperLevel, tag, message: msg });
  }
  return `[${timestamp}] [${upperLevel}] [${tag}] ${msg}`;
}

export function createLogger(tag: string) {
  const emit = (level: LogLevel, args: unknown[]) => {
    if (LOG_LEVELS[level] < LOG_LEVELS[getMinLevel()]) return;

    const line = formatLine(level, tag, args);

    // Console output
    const fn =
      level === 'debug'
        ? console.debug
        : level === 'warn'
          ? console.warn
          : level === 'error'
            ? console.error
            : console.log;
    fn(line);
  };

  return {
    debug: (...args: unknown[]) => emit('debug', args),
    info: (...args: unknown[]) => emit('info', args),
    warn: (...args: unknown[]) => emit('warn', args),
    error: (...args: unknown[]) => emit('error', args),
  };
}

/**
 * DeepSteam 2026-12-22 (ADR 0028): the log of a loop that retries on a timer. A failure is
 * written when it first appears or changes, then at most once per `everyMs` with a count.
 */
export function createRepeatedFailureLog(
  write: (message: string, error: unknown) => void,
  everyMs = 10 * 60_000,
) {
  let last: string | undefined;
  let writtenAt = 0;
  let repeats = 0;
  return {
    failed(message: string, error: unknown): void {
      const key = `${message}\n${error instanceof Error ? error.message : String(error)}`;
      if (key !== last) repeats = 0;
      else if (Date.now() - writtenAt < everyMs) {
        repeats += 1;
        return;
      }
      write(repeats ? `${message} (${repeats} more times since the last entry)` : message, error);
      last = key;
      writtenAt = Date.now();
      repeats = 0;
    },
    recovered(): void {
      last = undefined;
    },
  };
}
