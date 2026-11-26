# Mastery source-of-truth inventory (P0)

Scope: the four facts that must each have one owner:

```text
session snapshot
question card payload
attempt
execution entry
```

This document records the current sources before consolidation. It is a
read-only inventory; no behaviour is changed here.

## 1. Current sources

### Session snapshot

| Item | Value |
| --- | --- |
| Snapshot object | `ControlState.to_dict()`（`control_plane.py`）；不是 `MasteryTurnPolicy` |
| API | `GET /api/mastery-paths/state` exposes `control` and `has_pending_question`; the card projection is on `GET /api/mastery-paths/topics/{path_id}` as `pending_question` |
| UI | `MasteryStudy.tsx` reads `topic.control`, built from `_read_projection(progress, now=...)` |
| Persisted hint | `mastery_paths.state_json.control_state` |
| Known issue | API and UI are equal only while the time projection does not move; they are not interchangeable |
| Known issue | UI also reads card data from message payload, not from this snapshot |

`MasteryTurnPolicy` is a separate object used only for the tool gate. It has
`coverage` / `brief_hash` and does **not** carry `has_pending_question`,
`summary`, `intent`, or `estimated_minutes`; it is not an API snapshot.

The snapshot should answer:

```text
state_id
pending_action
allowed_tools
objective_id
estimated_minutes
summary.due_count  (review_due only)
```

### Question card payload

| Item | Value |
| --- | --- |
| Writer | `MasteryQuizTool` / `MasteryExplainTool` -> tool result metadata |
| Storage | `turn_events.metadata_json.tool_metadata.mastery_quiz / mastery_question` |
| UI reader | `lib/mastery-question.ts::readPosedQuestion()` reads `tool_metadata.mastery_question`; `ChatMessageList` only consumes it |
| Second copy | `mastery_paths.state_json.pending_question` |
| Known issue | The card renders from the message payload; editing `pending_question` alone does not change the page |

This is the dual-source defect observed in the empty-options test:

```text
state DB changed -> page unchanged
turn payload changed -> page changed
```

### Attempt

| Item | Value |
| --- | --- |
| Writer | `MasteryGradeTool` / `MasteryAssessTool` |
| Storage | `mastery_interactions` + `mastery_events` |
| Scheduler input | interaction result + review queue |
| Turn-level key | `client_submission_id` exists (start-turn -> `turn_submissions`), but mastery card submits and skips do **not** carry it |
| Attempt-level key | `interaction_id` + `replayed` only |
| Known issue | The general turn path is idempotent; the mastery card path is outside that key |

### Execution entry

| Item | Value |
| --- | --- |
| Capability | `MasteryPathCapability.run` |
| Loop | `MasteryLoopPipeline` -> `AgenticLoopPipeline.run` |
| Harness | disabled for mastery (`harness_enabled() and not mastery_mode`) |
| Policy resolve | capability + pipeline fallback + harness fallback |
| Known issue | there are still three resolve fallbacks, even though normal path resolves once |

## 2. Conflicts found

### Conflict A: snapshot vs card payload

```text
snapshot says review_due / quiz
snapshot already exposes pending_question
UI still renders turn_events tool payload
pending_question also exists in state_json
```

Consequence: the snapshot has the open card, but the UI ignores it; a card can
be stale or missing while the snapshot is correct.

### Conflict B: attempt vs pending_question

```text
attempt lives in mastery_interactions
pending question lives in state_json
```

Consequence: an abandoned/graded interaction and a pending question can
disagree, producing false grades or stranded cards.

### Conflict C: three policy fallbacks

```text
MasteryPathCapability.run
MasteryLoopPipeline.run
integration/harness_turn.run_pipeline
```

Consequence: the "one resolve" rule depends on which entry ran first.

### Conflict D: UI reads two stores

```text
control <- /api/mastery-paths/state
card    <- turn_events payload
```

Consequence: changing state alone cannot repair the page.

## 3. Target

```text
one snapshot per turn
one card payload per question
one attempt per submission
one execution entry per mastery turn
```

Proposed rule:

```text
snapshot owns state + action + allowed tools
card payload owns the visible card (validated at write time)
attempt owns the learner's answer and idempotency key
turn_events is an audit log, not a second state store
```

## 4. Required decisions

1. Does the card payload become a projection of the snapshot, or does the
   snapshot carry the current card payload?
2. `client_submission_id` already exists at the start-turn boundary
   (`turn_submissions`). The decision is whether mastery card answers and
   skips join that same key, not where the key is minted.
3. Are `mastery_interactions` and `pending_question` one row or two views?
4. Which resolve fallback is allowed to remain after P0?

## 5. Acceptance for P0

```text
A card shown by the UI can be derived from one snapshot + one card payload.
Changing state alone does not leave a stale card.
Changing payload alone cannot bypass schema validation.
A repeated submit maps to one attempt.
```

Status: inventory complete; consolidation not started.
