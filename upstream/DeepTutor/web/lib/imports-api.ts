import { apiFetch, apiUrl } from "@/lib/api";
import { invalidateClientCache, withClientCache } from "@/lib/client-cache";
import type { ImportSource, NormalizedSession } from "@/lib/chat-import/types";
import type { SessionSummary } from "@/lib/session-api";

/** Per-session outcome echoed back by the import endpoint. */
export interface ImportSessionOutcome {
  external_id: string;
  session_id?: string;
  imported: boolean;
  reason?: string;
}

export interface ImportResult {
  imported: number;
  skipped: number;
  sessions: ImportSessionOutcome[];
}

const IMPORTED_CACHE_KEY = "imported-sessions";

/** Most conversations one request may carry, and roughly how much text. */
const BATCH_SESSIONS = 100;
const BATCH_CHARACTERS = 8_000_000;
/** The server lists at most this many conversations at a time. */
const LIST_PAGE = 200;

function* batches(sessions: NormalizedSession[], limit: number) {
  let batch: NormalizedSession[] = [];
  let characters = 0;
  for (const session of sessions) {
    const size = session.messages.reduce((sum, message) => sum + message.content.length, 0);
    if (batch.length && (batch.length >= limit || characters + size > BATCH_CHARACTERS)) {
      yield batch;
      batch = [];
      characters = 0;
    }
    batch.push(session);
    characters += size;
  }
  if (batch.length) yield batch;
}

/**
 * Upload conversations a part at a time: the server refuses more than 1000 in
 * one request, and years of history do not fit in one body. Importing the same
 * conversation again changes nothing, so a retry after a lost connection skips
 * what has already arrived.
 */
export async function importChatHistory(
  source: ImportSource,
  sessions: NormalizedSession[],
  options?: {
    agent?: { id: string; name: string };
    batchSize?: number;
    onProgress?: (done: number, total: number) => void;
  },
): Promise<ImportResult> {
  const combined: ImportResult = { imported: 0, skipped: 0, sessions: [] };
  let done = 0;
  try {
    for (const batch of batches(sessions, options?.batchSize ?? BATCH_SESSIONS)) {
      const response = await apiFetch(apiUrl("/api/imports/chat-history"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source,
          sessions: batch,
          agent_id: options?.agent?.id ?? "",
          agent_name: options?.agent?.name ?? "",
        }),
      });
      if (!response.ok) throw new Error(`Import failed: ${response.status}`);
      const result = (await response.json()) as ImportResult;
      combined.imported += result.imported;
      combined.skipped += result.skipped;
      combined.sessions.push(...result.sessions);
      done += batch.length;
      options?.onProgress?.(done, sessions.length);
    }
  } finally {
    if (done) invalidateClientCache(IMPORTED_CACHE_KEY);
  }
  return combined;
}

/** Every imported conversation, newest first. */
export async function listImportedSessions(
  options?: { force?: boolean },
): Promise<SessionSummary[]> {
  return withClientCache<SessionSummary[]>(
    IMPORTED_CACHE_KEY,
    async () => {
      const found = new Map<string, SessionSummary>();
      for (let offset = 0; ; offset += LIST_PAGE) {
        const response = await apiFetch(
          apiUrl(`/api/imports/chat-history?limit=${LIST_PAGE}&offset=${offset}`),
          { cache: "no-store" },
        );
        if (!response.ok) throw new Error(`Request failed: ${response.status}`);
        const page = ((await response.json()) as { sessions?: SessionSummary[] }).sessions ?? [];
        for (const session of page) found.set(session.session_id || session.id, session);
        if (page.length < LIST_PAGE) return [...found.values()];
      }
    },
    { force: options?.force, ttlMs: 15_000 },
  );
}
