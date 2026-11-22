# Failure taxonomy

Use one severity per finding. A report can contain several findings, but each
must be classified separately.

## P1 — user cannot finish the task

Examples:

- the answer never reaches the server ("未发送");
- a pending question is never answerable;
- a mastery review cannot start;
- a session opens the wrong topic;
- a save/restart loses the active question.

A P1 blocks release. The report must name the exact path and evidence.

## P2 — behavior is inconsistent or silently degraded

Examples:

- the correct payload is shown but its size/fields differ from the contract;
- a cache key includes a wrong parameter;
- a fallback appears where the model should have generated a hint;
- a tool is called in the wrong order but still succeeds.

A P2 does not block a local run, but it blocks claiming the feature is fully
validated.

## P3 — copy, layout, or polish

Examples:

- English fallback in a Chinese view;
- 77px leading gap;
- an action button requires scrolling in a long card;
- a generic fallback hint.

A P3 is recorded but does not block a run unless the product owner says so.

## Closure rule

A finding is closed only when:

```text
the failing path was re-run
the evidence is in the report
the subagent says the specific finding passed or is accepted as P3
```

Do not close a group because one member passed. Do not convert a P2 into a P1
or P3 just to unblock a release.
