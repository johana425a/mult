import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createInstance } from "i18next";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";

import MemoryHub from "@/components/memory/MemoryHub";
import MemoryL1Workbench from "@/components/memory/MemoryL1Workbench";
import MemoryWorkbench, {
  prepareDocForRender,
} from "@/components/memory/MemoryWorkbench";
import { recordPreview, recordTitle } from "@/components/memory/memory-records";
import { describeRun, type RunLine } from "@/components/memory/memory-run-lines";
import { topicGoalLine } from "@/components/space/learning/format";
import en from "@/locales/en/app.json";
import zh from "@/locales/zh/app.json";

/** Memory speaks of what a learner knows, not of how it is built (ADR 0097). */
const asked: { path: string; init?: RequestInit }[] = [];
let answer: (path: string, init?: RequestInit) => unknown = () => ({});
const replace = vi.fn();
const confirm = vi.fn(async () => true);

vi.mock("@/lib/api", () => ({
  apiUrl: (path: string) => path,
  apiFetch: async (path: string, init?: RequestInit) => {
    asked.push({ path, init });
    const body = await answer(path, init);
    return body instanceof Response ? body : new Response(JSON.stringify(body));
  },
}));
vi.mock("@/lib/llm-options", async (original) => ({
  ...(await original<object>()),
  listLLMOptions: async () => ({ options: [], active: null }),
}));
vi.mock("@/lib/ask-confirm", () => ({ askConfirm: () => confirm() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));
vi.mock("next/dynamic", () => ({
  default: () =>
    function Markdown({ content }: { content: string }) {
      return <div data-testid="markdown">{content}</div>;
    },
}));

const chinese = createInstance();
void chinese.use(initReactI18next).init({
  lng: "zh",
  resources: { zh: { translation: zh }, en: { translation: en } },
  keySeparator: false,
  nsSeparator: false,
  interpolation: { escapeValue: false },
});
const show = (page: ReactNode) =>
  render(<I18nextProvider i18n={chinese}>{page}</I18nextProvider>);

const STORED = `# notebook memory

## 主题

- 会用渗透压公式 [^1] <!--m_01MAG4PTDFS7GXH2V90RJ838GR-->

---

[^1]: notebook:n1
`;
const JARGON = /\bL[123]\b|LLM|trace|Ref\b|chunk|实体|轨迹|待提交|快照|预算|迭代|映射|镜像/i;

function server(path: string) {
  if (path.startsWith("/api/memory/overview"))
    return {
      docs: [
        { layer: "L2", key: "notebook", exists: true, entry_count: 4, backlog: 0 },
        { layer: "L3", key: "recent", exists: true, entry_count: 2, backlog: 0 },
      ],
      backups: [],
    };
  if (path.startsWith("/api/memory/snapshot/notebook/changes")) return { changes: [] };
  if (path.startsWith("/api/memory/snapshot/"))
    return {
      entities: path.includes("notebook")
        ? [
            { id: "3a563e6f", label: "渗透压", ts: "", content: "浓度差", metadata: {} },
            {
              id: "n1",
              label: "[公式] Π_1 · 生化笔记",
              ts: "",
              content:
                "# [公式] Π_1\n\n**User query**: 怎么算？\n\n**Summary**: Π 等于 iMRT\n\n正文",
              metadata: {},
            },
          ]
        : [],
      pending_changes: path.includes("notebook")
        ? [{ kind: "added", entity_id: "3a563e6f", label: "渗透压", ts: "" }]
        : [],
    };
  if (path.endsWith("/lines")) return { lines: [] };
  if (path.startsWith("/api/memory/doc/")) return { content: STORED };
  if (path.startsWith("/api/memory/settings"))
    return {
      update: { l2_budget: 3, l3_budget: 3 },
      audit: { l2_budget: 3, l3_budget: 3 },
      dedup: { iterations: 2, auto_after_update: true },
    };
  if (path.startsWith("/api/memory/runs?")) return { runs: [] };
  return {};
}

const run = (...payloads: Record<string, unknown>[]) =>
  payloads.map((payload, seq) => ({
    seq,
    ts: "",
    payload: payload as { stage: string },
  }));
const say = (line: RunLine) =>
  line.kind === "note" ? chinese.t(line.text, line.values) : `[${line.number}/${line.total}${line.again ? " 再问" : ""} ${line.state}]`;
const update = (...payloads: Record<string, unknown>[]) =>
  describeRun(run(...payloads), "update", "L2").map(say);

beforeEach(() => {
  asked.length = 0;
  answer = server;
  replace.mockClear();
  confirm.mockClear();
  confirm.mockResolvedValue(true);
});
afterEach(() => vi.clearAllMocks());

describe("the memory pages", () => {
  it("go from what is known about the learner to the records", async () => {
    show(<MemoryHub />);
    await screen.findByText("条，分 1 类");
    expect(
      screen.getAllByRole("heading", { level: 2 }).map((node) => node.textContent),
    ).toEqual(["关于你", "分类要点", "学习记录"]);
    expect(document.body.textContent).not.toMatch(JARGON);
  });

  it("show the text without the working title and the ids", async () => {
    show(<MemoryWorkbench layer="L2" initialKey="notebook" />);
    const text = (await screen.findByTestId("markdown")).textContent!;
    expect(text).toContain("会用渗透压公式");
    expect(text).toContain("[^1]: [");
    expect(text).not.toContain("# notebook memory");
    expect(text).not.toContain("---");
    expect(document.querySelector("aside")!.parentElement!.textContent).not.toMatch(
      /LLM|轨迹|预算|迭代/,
    );
    expect(screen.getByRole("button", { name: "开始整理" })).toBeEnabled();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("笔记本");
  });

  it("name each source by its record, and by its place while that is unknown", async () => {
    show(<MemoryWorkbench layer="L2" initialKey="notebook" />);
    await waitFor(() =>
      expect(screen.getByTestId("markdown").textContent).toContain(
        "[\\[公式\\] Π\\_1 · 生化笔记](/memory/l1?ref=notebook%3An1)",
      ),
    );
    const t = (key: string, values?: Record<string, unknown>) => chinese.t(key, values);
    expect(prepareDocForRender(STORED, "L2", t)).toContain(
      "[笔记本里的记录](/memory/l1?ref=notebook%3An1)",
    );
  });

  it("show the beginning of a record without the labels meant for the model", async () => {
    show(<MemoryL1Workbench initialSurface="notebook" />);
    expect(await screen.findByText("你：怎么算？ 总结：Π 等于 iMRT 正文")).toBeTruthy();
    const t = (key: string, values?: Record<string, unknown>) => chinese.t(key, values);
    const said = { label: "New conversation", content: "### user\n你好\n\n### assistant\n**好**" };
    expect(recordPreview(said, t)).toBe("你：你好 助手：好");
    expect(recordTitle(said.label, t)).toBe("新对话");
    // A learner's own first heading is not the title of the record.
    expect(recordPreview({ label: "草稿", content: "# 光反应\n在膜上" }, t)).toBe("光反应 在膜上");
  });

  it("keep a title the learner wrote, and links of all three kinds", () => {
    const t = (key: string, values?: Record<string, unknown>) => chinese.t(key, values);
    expect(prepareDocForRender("# 我的笔记\n\n- 甲\n", "L2", t)).toContain("# 我的笔记");
    expect(prepareDocForRender("# Recent summary\n\n[^1]: notebook\n", "L3", t).trim()).toBe(
      "[^1]: [笔记本里的要点](/memory/l2/notebook)",
    );
    expect(
      prepareDocForRender("[^1]: m_01MAG4PTDFS7GXH2V90RJ838GR\n", "L3", t),
    ).toContain("[查看这条要点](/memory/resolve?id=");
    expect(prepareDocForRender("[^1]: something\n", "L3", t)).toBe("[^1]: something\n");
  });

  it("name a record by its title and a change as a change", async () => {
    show(<MemoryL1Workbench initialSurface="notebook" />);
    await screen.findByText("渗透压");
    expect(screen.getAllByText("1 处变化").length).toBeGreaterThan(0);
    expect(document.body.textContent).not.toContain("3a563e6f");
    expect(document.body.textContent).not.toMatch(JARGON);
  });
});

describe("editing a memory", () => {
  const open = async () => {
    show(<MemoryWorkbench layer="L2" initialKey="notebook" />);
    await screen.findByTestId("markdown");
    fireEvent.click(screen.getByRole("button", { name: "编辑原文" }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "改过的内容" } });
  };

  it("is not called saved when it was not", async () => {
    await open();
    answer = (path, init) =>
      init?.method === "PUT" ? new Response("disk full", { status: 500 }) : server(path);
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() => expect(asked.some(({ init }) => init?.method === "PUT")).toBe(true));
    await act(async () => {});
    expect(screen.queryByText("已保存")).toBeNull();
    expect(screen.getByRole("textbox")).toHaveValue("改过的内容");
  });

  it("asks before another text takes its place", async () => {
    await open();
    confirm.mockResolvedValue(false);
    const list = within(screen.getAllByRole("list")[0]);
    fireEvent.click(list.getByRole("button", { name: /聊天/ }));
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    expect(replace).not.toHaveBeenCalled();
    expect(screen.getByRole("textbox")).toHaveValue("改过的内容");
    confirm.mockResolvedValue(true);
    fireEvent.click(list.getByRole("button", { name: /聊天/ }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/memory/l2/chat"));
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("never offers the text of one memory under the name of another", async () => {
    const failing = (path: string) =>
      path === "/api/memory/doc/L2/chat" ? new Response("busy", { status: 503 }) : server(path);
    answer = failing;
    show(<MemoryWorkbench layer="L2" initialKey="notebook" />);
    await screen.findByTestId("markdown");
    fireEvent.click(within(screen.getAllByRole("list")[0]).getByRole("button", { name: /聊天/ }));
    const again = await screen.findByRole("button", { name: "重试" });
    // Saving it here would have written the notebook's memory over this one.
    expect(screen.queryByTestId("markdown")).toBeNull();
    expect(screen.getByRole("button", { name: "编辑原文" })).toBeDisabled();
    answer = server;
    fireEvent.click(again);
    await screen.findByTestId("markdown");
    expect(screen.getByRole("button", { name: "编辑原文" })).toBeEnabled();
  });

  it("leaves a text that arrives after another was chosen", async () => {
    let late: (body: unknown) => void = () => {};
    answer = (path) => {
      if (path === "/api/memory/doc/L2/notebook") return new Promise((done) => { late = done; });
      return path === "/api/memory/doc/L2/chat" ? { content: "聊天的要点" } : server(path);
    };
    show(<MemoryWorkbench layer="L2" initialKey="notebook" />);
    fireEvent.click(within(screen.getAllByRole("list")[0]).getByRole("button", { name: /聊天/ }));
    expect((await screen.findByTestId("markdown")).textContent).toContain("聊天的要点");
    await act(async () => late({ content: "笔记本的要点" }));
    expect(screen.getByTestId("markdown").textContent).toContain("聊天的要点");
  });

  it("saves with the text it began with, and shows what was noted meanwhile", async () => {
    let sent: Record<string, string> = {};
    answer = (path, init) => {
      if (init?.method !== "PUT") return server(path);
      sent = JSON.parse(String(init.body));
      return { content: `${sent.content}\n- 刚刚记下的` };
    };
    await open();
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    expect((await screen.findByTestId("markdown")).textContent).toContain("刚刚记下的");
    expect(sent.base).toBe(STORED);
    expect(sent.content).not.toBe(STORED);
    expect(screen.getByText("已保存。这期间新记下的内容也留着。")).toBeVisible();
  });

  it("holds back a run that would write over it", async () => {
    await open();
    expect(screen.getByRole("button", { name: "开始整理" })).toBeDisabled();
    expect(screen.getByText("先保存或取消你的修改。")).toBeVisible();
  });
});

describe("what a run says", () => {
  const start = { stage: "run_started", mode: "update" };
  const part = (turn: number, total = 2) => [
    { stage: "progress", mode: "update", turn, total },
    { stage: "llm_io_start", turn, chunk_index: turn - 1 },
    { stage: "llm_io_end", turn, chunk_index: turn - 1, response: "{}", error: null },
  ];

  it("reads as sentences from start to finish", () => {
    expect(
      update(
        start,
        { stage: "trace_loaded", total: 5, new: 2 },
        { stage: "chunked", chunks: 2, budget: 3, chars: 900 },
        ...part(1),
        { stage: "doc_updated", action: "append_facts", undo_depth: 1 },
        { stage: "facts_extracted", kept: 2, added: 2 },
        ...part(2),
        { stage: "facts_extracted", kept: 0, added: 0 },
        { stage: "done", facts_added: 2, parts_unread: 0 },
        { stage: "progress", mode: "dedup", turn: 1, total: 2 },
        { stage: "llm_io_start", turn: 1 },
        { stage: "llm_io_end", turn: 1, response: "{}", error: null },
        { stage: "facts_extracted", turn: 1, edits: 0 },
        { stage: "done", edits_applied: 0, iterations_run: 1 },
        { stage: "progress", mode: "merge" },
        { stage: "done", rewrote: true },
        { stage: "run_ended", status: "done" },
      ),
    ).toEqual([
      "共 5 条学习记录，其中 2 条还没读过",
      "[1/2 read]",
      "记下 2 条要点",
      "[2/2 read]",
      "这一段没有需要记的",
      "[1/2 read]",
      "没有重复的内容",
      "整理完成",
    ]);
  });

  it("does not say there was nothing where something was left out", () => {
    expect(
      update(...part(1, 1), { stage: "refs_dropped", text: "甲" }, { stage: "facts_extracted", kept: 0, added: 0 }),
    ).toEqual(["[1/1 read]", "有一条和出处对不上，没有记下：甲"]);
  });

  it("says that it goes on once the model is back", () => {
    expect(
      update(
        start,
        { stage: "progress", mode: "update", turn: 1, total: 1 },
        { stage: "llm_io_start", turn: 1, chunk_index: 0 },
        { stage: "llm_io_end", turn: 1, response: "", error: "offline" },
        { stage: "waiting", message: "The model connection was interrupted." },
        ...part(1, 1),
        { stage: "facts_extracted", kept: 1, added: 1 },
        { stage: "run_ended", status: "done" },
      ),
    ).toEqual([
      "[1/1 failed]",
      "暂时连不上模型，恢复后会自己接着整理。",
      "[1/1 read]",
      "记下 1 条要点",
      "整理完成",
    ]);
  });

  it("does not call a run finished that left something out", () => {
    const lines = update(
      start,
      ...part(1, 1),
      { stage: "llm_io_start", turn: 1, chunk_index: 0 },
      { stage: "llm_io_end", turn: 1, response: "", error: null },
      { stage: "no_answer", turn: 1 },
      { stage: "done", facts_added: 0, parts_unread: 1 },
      { stage: "done", no_doc: true, rewrote: false },
      { stage: "run_ended", status: "done" },
    );
    expect(lines).toEqual([
      "[1/1 read]",
      "[1/1 再问 read]",
      "模型没有给出能用的回答，这一段下次再读。",
    ]);
  });

  it("says how much is left when the allowed parts are used up", () => {
    const tidied = (mode: "update" | "audit") =>
      describeRun(
        run(
          { stage: "run_started", mode },
          { stage: "chunked", chunks: 1, left: 17 },
          { stage: "progress", mode, turn: 1, total: 1 },
          { stage: "llm_io_start", turn: 1, chunk_index: 0 },
          { stage: "llm_io_end", turn: 1, response: "{}", error: null },
          { stage: "done", facts_added: 0, parts_unread: 0 },
          { stage: "run_ended", status: "done" },
        ),
        mode,
        "L2",
      ).map(say);
    expect(tidied("update")).toEqual([
      "[1/1 read]",
      "这次能读的段数用完了，还有 17 段没读。再整理一次会接着读。",
    ]);
    expect(tidied("audit")).toEqual([
      "[1/1 read]",
      "这次能读的段数用完了，还有 17 段没有核对。想全部核对，把“最多读几段”调大。",
    ]);
  });

  it("says when there was nothing to do", () => {
    expect(update(start, { stage: "done", no_new_input: true }, { stage: "run_ended", status: "done" }))
      .toEqual(["没有新的内容要读"]);
    expect(
      describeRun(run({ stage: "done", no_doc: true }, { stage: "run_ended", status: "done" }), "audit", "L2").map(say),
    ).toEqual(["这里还没有内容，先更新一次记忆。"]);
  });

  it("keeps the reason of a failure and what is saved", () => {
    const lines = describeRun(
      run(start, { stage: "error", message: "The model connection was interrupted." }, { stage: "run_ended", status: "error" }),
      "update",
      "L2",
    );
    expect(lines).toHaveLength(1);
    expect(lines[0]).toMatchObject({ problem: "The model connection was interrupted.", tone: "warn" });
    expect(say(lines[0])).toBe("整理好的部分都保存了，没读到的下次接着读。");
  });

  it("has every sentence in both languages", () => {
    const everything = [
      ...describeRun(
        run(
          { stage: "trace_loaded", total_l2_entries: 1, new_l2_entries: 1 },
          { stage: "refs_dropped", text: "甲" },
          ...["replace", "delete", "insert"].map((op) => ({ stage: "op_applied", op })),
          { stage: "op_applied", applied: 2, rejected: 0 },
          { stage: "op_rejected" },
          { stage: "undo_applied" },
          { stage: "cancelled" },
          { stage: "error", message: "" },
        ),
        "audit",
        "L3",
      ),
    ];
    expect(everything).toHaveLength(10);
    for (const line of everything) {
      if (line.kind !== "note") continue;
      expect(zh).toHaveProperty([line.text]);
      expect(en).toHaveProperty([line.text]);
      expect(say(line)).toMatch(/[\u4e00-\u9fff]/);
    }
  });
});

it("does not repeat the name of a learning goal below itself", () => {
  const goal = (name: string, description: string, words = "") =>
    topicGoalLine({ name, metadata: { description, goal: words } });
  expect(goal("细胞膜", " 细胞膜 ")).toBe("");
  expect(goal("细胞膜", "", "细胞膜")).toBe("");
  expect(goal("细胞膜", "能讲清楚物质怎样进出细胞")).toBe("能讲清楚物质怎样进出细胞");
});
