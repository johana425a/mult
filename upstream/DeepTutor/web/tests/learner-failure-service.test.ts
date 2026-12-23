import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";

import { classifyTurnFailure, learnerFailureCopy } from "../lib/learner-failure";

test("a task service that does not answer is not blamed on the model", () => {
  for (const code of ["harness_unavailable", "host_unavailable", "execution_task_stalled"]) {
    const failure = classifyTurnFailure({ code });
    assert.equal(failure.kind, "service_down", code);
    assert.equal(failure.autoRetry, classifyTurnFailure({ code: "model_overloaded" }).autoRetry);
  }
  const copy = learnerFailureCopy({ kind: "service_down", language: "zh", canRetry: true });
  assert.match(copy.text, /本机服务刚才没有响应/);
  assert.doesNotMatch(copy.text, /模型/);
});

// The Host passes on the sentence of integration/model_failures.py, not its code.
test("each sentence about a failed model call has its own kind", () => {
  const source = readFileSync(join(process.cwd(), "../../../integration/model_failures.py"), "utf8");
  for (const [sentence, kind] of [
    ["The selected model account needs authorization. Reconnect it in model settings.", "setup_needed"],
    ["The model service is busy. Wait a moment and try again.", "busy"],
    ["The selected provider reports a usage limit for this account. Check that account quota.", "usage_limit"],
    ["MODEL_NOT_FOUND: The provider does not offer the selected model. Check its name and address in model settings.", "model_missing"],
    ["MODEL_ACCESS_BLOCKED: The model service takes no requests from this network, or the protection of its website stopped this one. The API key is not the reason. Check where the proxy or VPN leads, or choose a model of another service.", "blocked"],
    ["MODEL_ADDRESS_WRONG: There is no model service at the address of this connection. In model settings, enter the base URL from the documentation of the provider; it usually ends in /v1.", "address_wrong"],
    ["The request exceeds the context window of the selected model.", "too_long"],
    ["The model could not accept this request as sent. It was not retried unchanged.", "rejected"],
    ["The model service is overloaded right now. Wait a moment and try again.", "busy"],
    ["The model connection was interrupted. Check the network or proxy and retry; the selected model has not been changed.", "connection"],
    ["The saved model selection changed or expired. Select the intended model again.", "setup_changed"],
  ]) {
    assert.ok(source.includes(sentence), sentence);
    const partial = " A partial response was retained; it was not automatically replayed.";
    for (const content of [sentence, sentence + partial])
      assert.equal(classifyTurnFailure({ code: "PI_AI_ERROR", content }).kind, kind, content);
  }
});
