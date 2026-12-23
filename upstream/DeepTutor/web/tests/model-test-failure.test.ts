import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { modelTestAdvice } from "../lib/model-test-failure";

const zh = JSON.parse(
  readFileSync(path.resolve(process.cwd(), "locales/zh/app.json"), "utf8"),
) as Record<string, string>;
const said = (code: unknown, detail = "") => zh[modelTestAdvice(code, detail)];

test("a failed model test says what to check, in the learner's language", () => {
  const raw = "Error code: 401 - {'error': {'message': 'Incorrect API key provided'}}";
  assert.match(said("account_sign_in_required", raw), /密钥/);
  assert.match(said("model_rate_or_quota_limit", "Insufficient Balance"), /额度|余额/);
  assert.match(said("model_not_found", "The model `x` does not exist"), /模型 ID/);
  assert.match(said("model_connection_failed", "Connection error."), /地址和网络/);
  assert.match(said("provider_unavailable", "Error code: 503"), /很忙/);
  assert.match(said("provider_rejected", "Error code: 400"), /拒绝/);
  assert.match(said("model_tools_unsupported", "does not support tools"), /支持工具调用/);
  assert.match(said("model_address_wrong", "[custom] Error calling LLM: Connection error."), /\/v1/);
  assert.match(said("model_access_blocked", "HTTP 403: Your request was blocked."), /和 API 密钥无关/);
  assert.match(said("model_window_too_small", "MODEL_WINDOW_TOO_SMALL: 4096"), /32K/);
  assert.match(said("internal_error", "LLM returned an empty response."), /测试详情/);
  assert.match(said(undefined, "something else"), /测试详情/);
});

test("an address that cannot serve embeddings is named as the reason", () => {
  assert.match(said("internal_error", "Embedding endpoint URL is empty. Current Settings endpoint is ''."), /还没有填写地址/);
  assert.match(said("internal_error", "vLLM / LM Studio embedding endpoint must end with /embeddings. Current Settings endpoint is 'http://x/y'."), /\/embeddings/);
  assert.match(said(undefined, "Ollama embedding endpoint must be the full /api/embed URL."), /完整地址/);
});
