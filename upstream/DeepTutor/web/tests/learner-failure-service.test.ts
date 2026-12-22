import assert from "node:assert/strict";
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
