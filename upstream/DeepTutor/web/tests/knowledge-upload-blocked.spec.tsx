import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import KbDocumentsSection from "@/components/knowledge/KbDocumentsSection";
import KbStatusBadge from "@/components/knowledge/KbStatusBadge";
import { DEFAULT_UPLOAD_POLICY, type KnowledgeBase } from "@/lib/knowledge-helpers";
import zh from "@/locales/zh/app.json";

const words = zh as Record<string, string>;
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values: Record<string, unknown> = {}) =>
      (words[key] ?? key).replace(/{{(\w+)}}/g, (_, name) => String(values[name])),
  }),
}));
vi.mock("@/features/knowledge/api/files", async (original) => ({
  ...(await original<typeof import("@/features/knowledge/api/files")>()),
  listKnowledgeBaseFiles: async () => [],
}));

afterEach(cleanup);

async function page(kb: Partial<KnowledgeBase>) {
  const base: KnowledgeBase = { name: "生化", ...kb };
  const { container } = render(
    <>
      <KbStatusBadge kb={base} />
      <KbDocumentsSection
        kb={base}
        uploadPolicy={DEFAULT_UPLOAD_POLICY}
        history={[]}
        onClearHistory={() => {}}
        onUpload={async () => {}}
      />
    </>,
  );
  await screen.findByText("添加文档");
  return container.textContent ?? "";
}

describe("a knowledge base that takes no files says why, in the learner's language", () => {
  it.each([
    [{ status: "processing" }, "还在处理中，请等它完成后再试"],
    [{ status: "initializing" }, "还在处理中，请等它完成后再试"],
    [{ status: "unknown" }, "需要重新索引后才能上传"],
    [{ status: "ready", metadata: { embedding_status: "missing" } }, "绑定的嵌入模型已删除"],
    [{ status: "ready", metadata: { embedding_status: "changed" } }, "绑定的嵌入模型与索引不匹配"],
    [{ status: "error", metadata: { embedding_status: "unconfigured" } }, "绑定的嵌入模型配置不完整"],
  ] as [Partial<KnowledgeBase>, string][])("%j", async (kb, reason) => {
    const shown = await page(kb);
    expect(shown).toContain(reason);
    expect(shown).not.toMatch(/processing|initializing|unknown/);
  });

  it("says nothing of the kind while files can be added", async () => {
    expect(await page({ status: "ready" })).not.toMatch(/还在处理中|重新索引|嵌入模型(已|与|配置)/);
  });
});
