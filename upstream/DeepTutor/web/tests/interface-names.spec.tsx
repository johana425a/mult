import { afterEach, expect, it, vi } from "vitest";
import { DASHBOARD_GROUPS } from "@/components/space/SpaceDashboard";
import { shownDescription } from "@/lib/builtin-descriptions";
import { getCoWriterDocument, listCoWriterDocuments } from "@/lib/co-writer-api";
import zh from "@/locales/zh/app.json";

const fetcher = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  apiFetch: fetcher,
}));
afterEach(() => fetcher.mockReset());

const words = zh as Record<string, string>;
const t = (key: string) => words[key] ?? key;

it("a card in the learning space has the name of the page it opens", () => {
  // The pages take their title from the locale; the cards carry their own.
  const cards = DASHBOARD_GROUPS.flatMap((group) => group.items);
  const named = cards.filter((card) => words[card.title.en]);
  expect(named.length).toBeGreaterThanOrEqual(9);
  for (const card of named) {
    expect([card.key, card.title.zh]).toEqual([card.key, words[card.title.en]]);
  }
});

it("translates what the product wrote and leaves what the learner wrote", () => {
  const teacher =
    "Patient Socratic tutor who guides through questions instead of giving direct answers";
  expect(shownDescription(teacher, t)).toBe(words[teacher]);
  // "New" has a translation too, but here it is the learner's own text.
  expect(shownDescription("New", t)).toBe("New");
});

it("a draft without a name leaves the name to the page", async () => {
  const draft = { id: "1", title: "Untitled draft", content: "" };
  fetcher.mockResolvedValue({ ok: true, json: async () => draft });
  expect((await getCoWriterDocument("1")).title).toBe("");
  fetcher.mockResolvedValue({
    ok: true,
    json: async () => ({ documents: [draft, { ...draft, title: "细胞膜" }] }),
  });
  expect((await listCoWriterDocuments()).map((row) => row.title)).toEqual([
    "",
    "细胞膜",
  ]);
});

it("counts as many conversations as the page behind the card lists", async () => {
  // It stopped at the first page of them, and the page showed all.
  const rows = Array.from({ length: 1236 }, (_, number) => ({
    session_id: `s${number}`,
    title: `${number}`,
    preferences: { archived: number < 6 },
  }));
  fetcher.mockImplementation(async (url: string) => {
    const query = new URL(url, "http://local").searchParams;
    const offset = Number(query.get("offset"));
    return { ok: true, json: async () => ({ sessions: rows.slice(offset, offset + Number(query.get("limit"))) }) };
  });
  const cards = DASHBOARD_GROUPS.flatMap((group) => group.items);
  const history = cards.find((card) => card.key === "chat_history");
  expect(await history?.load?.()).toBe(1230);
});
