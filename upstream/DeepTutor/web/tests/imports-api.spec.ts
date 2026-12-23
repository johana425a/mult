import { afterEach, describe, expect, it, vi } from "vitest";

import { importChatHistory, listImportedSessions } from "@/lib/imports-api";
import type { NormalizedSession } from "@/lib/chat-import/types";

describe("importChatHistory", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("does not send an empty import request", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    expect(await importChatHistory("codex", [])).toEqual({ imported: 0, skipped: 0, sessions: [] });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("uploads a long history a part at a time, for its agent", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 2,
            skipped: 0,
            sessions: [
              { external_id: "s1", imported: true },
              { external_id: "s2", imported: true },
            ],
          }),
          { status: 200 },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 0,
            skipped: 1,
            sessions: [{ external_id: "s3", imported: false }],
          }),
          { status: 200 },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);
    const sessions = ["s1", "s2", "s3"].map(
      (external_id): NormalizedSession => ({
        external_id,
        title: external_id,
        source_cwd: "",
        created_at: 1,
        updated_at: 1,
        messages: [{ role: "user", content: "hello" }],
      }),
    );
    const progress: number[] = [];

    const result = await importChatHistory("codex", sessions, {
      agent: { id: "a1", name: "My agent" },
      batchSize: 2,
      onProgress: (done) => progress.push(done),
    });

    expect(fetchMock).toHaveBeenCalledTimes(2);
    const firstBody = JSON.parse(fetchMock.mock.calls[0][1].body as string);
    const secondBody = JSON.parse(fetchMock.mock.calls[1][1].body as string);
    expect(firstBody.source).toBe("codex");
    for (const body of [firstBody, secondBody])
      expect(body).toMatchObject({ agent_id: "a1", agent_name: "My agent" });
    expect(firstBody.sessions).toHaveLength(2);
    expect(secondBody.sessions).toHaveLength(1);
    expect(progress).toEqual([2, 3]);
    expect(result).toMatchObject({ imported: 2, skipped: 1 });
    expect(result.sessions).toHaveLength(3);
  });

  it("does not put very long conversations into one request", async () => {
    const fetchMock = vi.fn(async (_url: string, init: RequestInit) => {
      const { sessions } = JSON.parse(init.body as string);
      return new Response(JSON.stringify({ imported: sessions.length, skipped: 0, sessions: [] }));
    });
    vi.stubGlobal("fetch", fetchMock);
    const sessions = ["a", "b", "c"].map((external_id): NormalizedSession => ({
      external_id, title: "", source_cwd: "", created_at: 1, updated_at: 1,
      messages: [{ role: "user", content: "x".repeat(external_id === "b" ? 9_000_000 : 10) }],
    }));
    expect((await importChatHistory("claude_code", sessions)).imported).toBe(3);
    expect(fetchMock.mock.calls.map(([, init]) => JSON.parse(init.body as string).sessions.length)).toEqual([1, 1, 1]);
  });
});

describe("listImportedSessions", () => {
  afterEach(() => vi.unstubAllGlobals());
  const rows = Array.from({ length: 460 }, (_, index) => ({ id: `s${index}`, session_id: `s${index}` }));

  it("lists every imported conversation, also beyond the first page", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      const query = new URL(url, "http://localhost").searchParams;
      const offset = Number(query.get("offset"));
      // A conversation continued meanwhile moves up, so a page can repeat one.
      const from = Math.max(0, offset - 1);
      return new Response(JSON.stringify({ sessions: rows.slice(from, from + Number(query.get("limit"))) }));
    }));
    const found = await listImportedSessions({ force: true });
    expect(found.map((row) => row.session_id)).toEqual(rows.map((row) => row.session_id));
  });

  it("fails as a whole when a page fails", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => url.includes("offset=0")
      ? new Response(JSON.stringify({ sessions: rows.slice(0, 200) }))
      : new Response("", { status: 503 })));
    await expect(listImportedSessions({ force: true })).rejects.toThrow("503");
  });
});
