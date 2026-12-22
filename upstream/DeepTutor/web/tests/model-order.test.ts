import assert from "node:assert/strict";
import test from "node:test";

import { orderedModelIds } from "../lib/model-order";

// Part of what OpenAI returned on 2026-12-22, in its order.
const OPENAI = [
  "gpt-4o-mini-transcribe-2025-12-15", "chat-latest", "gpt-5.5-pro", "gpt-realtime-translate", "gpt-audio-2025-08-28",
  "tts-1-1106", "gpt-4.1-mini", "gpt-image-2.5-sunburst", "gpt-6-luna", "omni-moderation-latest", "gpt-5.4-mini",
  "tts-1-hd", "whisper-1", "gpt-live-1", "gpt-4o", "gpt-6.1-terra", "gpt-5.4", "gpt-5.4-mini-2026-03-17", "tts-1",
  "text-embedding-3-small", "gpt-4o-mini-tts", "text-embedding-ada-002", "text-embedding-3-large", "gpt-6-sol",
  "gpt-4o-2024-08-06", "gpt-4o-2024-11-20", "gpt-image-2",
];

test("the models of a service come first and nothing is left out", () => {
  const first = (service: Parameters<typeof orderedModelIds>[1], count: number) =>
    orderedModelIds(OPENAI, service).slice(0, count);
  assert.deepEqual(first("embedding", 3), ["text-embedding-3-large", "text-embedding-3-small", "text-embedding-ada-002"]);
  assert.deepEqual(first("tts", 4), ["gpt-4o-mini-tts", "tts-1", "tts-1-1106", "tts-1-hd"]);
  assert.deepEqual(first("stt", 2), ["gpt-4o-mini-transcribe-2025-12-15", "whisper-1"]);
  assert.deepEqual(first("imagegen", 2), ["gpt-image-2.5-sunburst", "gpt-image-2"]);
  for (const service of ["llm", "embedding", "tts", "videogen"] as const)
    assert.deepEqual([...orderedModelIds(OPENAI, service)].sort(), [...OPENAI].sort());
});

test("chat models stand newest first, a plain name before its variants", () => {
  const chat = [
    "chat-latest", "gpt-6.1-terra", "gpt-6-luna", "gpt-6-sol", "gpt-5.5-pro", "gpt-5.4", "gpt-5.4-mini",
    "gpt-5.4-mini-2026-03-17", "gpt-4.1-mini", "gpt-4o", "gpt-4o-2024-11-20", "gpt-4o-2024-08-06",
  ];
  assert.deepEqual(orderedModelIds(OPENAI, "llm").slice(0, chat.length), chat);
  assert.deepEqual(orderedModelIds(OPENAI, "task").slice(0, chat.length), chat);
});

test("a list of another provider keeps its makers together", () => {
  assert.deepEqual(
    orderedModelIds(["z-ai/glm-5", "deepseek/deepseek-v4", "baai/bge-m3", "deepseek/deepseek-v4.1"], "llm"),
    ["deepseek/deepseek-v4.1", "deepseek/deepseek-v4", "z-ai/glm-5", "baai/bge-m3"],
  );
});
