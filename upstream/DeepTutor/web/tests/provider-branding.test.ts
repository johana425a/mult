import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

import { formatConfiguredProviderName, formatProviderLabel, usageProviderName } from "@/lib/provider-branding";

const backend = (file: string) => fs.readFileSync(path.join(process.cwd(), "..", "deeptutor", ...file.split("/")), "utf8");

test("every kind of custom connection the service names is Chinese for a Chinese learner", () => {
  const sources = ["services/provider_registry.py", "services/config/provider_runtime.py", "api/routers/settings.py"].map(backend).join("\n");
  const kinds = new Set([...sources.matchAll(/"(Custom|Custom \([^"]+\)|[^"]+ \(Custom\))"/g)].map((match) => match[1]));
  assert.ok(kinds.size >= 6, [...kinds].join(", "));
  for (const kind of kinds) assert.match(formatProviderLabel("custom", kind, "zh"), /^自定义/, kind);
  assert.equal(formatProviderLabel("custom", "Custom (OpenAI API)", "en"), "Custom (OpenAI API)");
});

test("a brand and a name the learner chose stay as they are", () => {
  assert.equal(formatProviderLabel("deepseek", "DeepSeek", "zh"), "DeepSeek");
  assert.equal(formatConfiguredProviderName("custom", "硅基流动", "zh"), "硅基流动");
  assert.equal(formatConfiguredProviderName("custom", "My gateway", "zh"), "My gateway");
  assert.equal(formatConfiguredProviderName("custom", "OpenAI Compatible", "zh"), "自定义（兼容 OpenAI 的接口）");
  assert.equal(formatConfiguredProviderName("custom", "OpenAI Compatible", "en"), "OpenAI Compatible");
});

test("the usage table names providers, not program parts", () => {
  assert.equal(usageProviderName("custom", "zh"), "自定义");
  assert.equal(usageProviderName("custom", "en"), "Custom");
  assert.equal(usageProviderName("siliconflow", "zh"), "SiliconFlow");
  assert.equal(usageProviderName("OpenAICompatProvider", "zh"), "");
  assert.equal(usageProviderName("some-gateway", "zh"), "some-gateway");
});
