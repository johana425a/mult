import { afterEach, expect, it, vi } from "vitest";

import { listSessions, searchSessions } from "@/lib/session-api";

afterEach(() => { vi.unstubAllGlobals(); });

it("names a conversation by its first message until it has a title", async () => {
  const row = (id: string, title: string, first_message: string) => ({ id, session_id: id, title, first_message });
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({
    sessions: [
      row("stopped", "New conversation", "What do\n mitochondria do?"),
      row("named", "Mitochondria", ""),
      row("empty", "New conversation", ""),
    ],
    total: 3,
  })));
  const names = ["What do mitochondria do?", "Mitochondria", "New conversation"];
  expect((await listSessions(50, 0, { force: true })).map((session) => session.title)).toEqual(names);
  expect((await searchSessions("mito")).sessions.map((session) => session.title)).toEqual(names);
});
