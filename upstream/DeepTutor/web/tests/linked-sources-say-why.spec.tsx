import { render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import KbGitHubSourcesSection from "@/components/knowledge/KbGitHubSourcesSection";
import KbWebSourcesSection from "@/components/knowledge/KbWebSourcesSection";
import * as sourcesApi from "@/features/knowledge/api/sources";
import { initI18n } from "@/i18n/init";

initI18n("zh");

const WEBSITE = {
  id: "w1",
  url: "https://example.com/docs/",
  max_depth: 3,
  max_pages: 50,
  enabled: true,
  auto_sync_enabled: true,
  sync_interval_hours: 24,
  page_count: 10,
  last_synced_at: "2026-12-24T01:00:00Z",
  last_sync_status: "success",
  last_sync_error: null as string | null,
  added_at: "2026-12-20T01:00:00Z",
};

const JOB = {
  owner_id: "o",
  kb_name: "笔记",
  source_id: "w1",
  state: "error",
  next_run_at: 0,
  attempt: 1,
  error: null as string | null,
  cancel_requested: false,
};

beforeEach(() => {
  vi.restoreAllMocks();
});

async function website(source: object, job?: object) {
  vi.spyOn(sourcesApi, "listWebSources").mockResolvedValue([{ ...WEBSITE, ...source }]);
  vi.spyOn(sourcesApi, "listWebSourceSyncJobs").mockResolvedValue(job ? [{ ...JOB, ...job }] : []);
  render(<KbWebSourcesSection kbName="笔记" />);
  await screen.findByText(WEBSITE.url);
}

it("says that some pages could not be read, and that what was read of them stays", async () => {
  await website({
    last_sync_error: "Pages that could not be read this time: 3. What was read of them before stays.",
  });
  expect(screen.getByText("状态: 成功")).toBeDefined();
  expect(screen.getByText("这次有 3 页没读到，以前读到的内容还留着。").className).not.toContain("red");
});

it("says once why a website could not be updated", async () => {
  const why = "The website could not be reached. Check the address and your network, then try again.";
  await website({ last_sync_status: "error", last_sync_error: why }, { error: why });
  expect(screen.getByText("状态: 失败")).toBeDefined();
  expect(screen.getAllByText("连不上这个网站。请检查网址和网络，然后重试。")).toHaveLength(1);
});

it("words the state of the schedule", async () => {
  await website({}, { state: "cancelled" });
  expect(screen.getByText(/: 已取消$/)).toBeDefined();
});

it("words the state and the reason of a linked repository", async () => {
  vi.spyOn(sourcesApi, "listGitHubSources").mockResolvedValue([
    {
      id: "g1",
      repo: "someone/notes",
      branch: "main",
      path: "",
      glob: "*.md",
      enabled: true,
      added_at: "2026-12-20T01:00:00Z",
      last_synced_sha: "",
      last_synced_at: "",
      last_sync_status: "error",
      last_sync_error: "GitHub API 500: Traceback (most recent call last)",
      files_synced: 0,
    },
  ]);
  render(<KbGitHubSourcesSection kbName="笔记" />);
  await screen.findByText("someone/notes");
  expect(screen.getByText("状态: 失败")).toBeDefined();
  expect(document.body.textContent).not.toContain("Traceback");
});
