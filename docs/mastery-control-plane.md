# Mastery control plane

Status: active
Date: 2026-11-25
Scope: `mastery_path` study, review, wrong-answer repair, micro drill, restate,
chapter test, module close-out, next module.

This document is the single architecture anchor for the control-plane work. Read
it before changing mastery state, tools, or close-out UI. Update its **Current
phase** and **Next slice** at the end of every round.

## 1. Decision

```text
Program owns state and transition.
Model owns content only: explain, ask, judge against a rubric.
```

The model never chooses the mode, the card type, whether a point is mastered, or
which objective comes next. It receives a snapshot with one allowed action.

```text
MasteryState
  state_id
  mode
  objective_id
  pending_action
  allowed_actions
  blockers
  summary
```

Frontend reads the same snapshot. It must not compose `mode + next + pending +
module_summary` on its own.

## 2. States and owners

| state_id | meaning | owner | allowed action |
| --- | --- | --- | --- |
| `review_due` | A due point waits to be re-tested | control plane from review queue | `quiz` |
| `study_explain` | New material must be taught before grading | control plane, card posted by explain tool | `explain` |
| `study_quiz` | One choice question is open | control plane + `PendingQuestion` | `quiz` |
| `wrong_reteach` | Last answer was wrong; teach before retry | control plane, card posted by reteach | `reteach` |
| `micro_drill` | Wrong-point queue is being cleared | control plane + micro queue | `micro_drill` |
| `study_restate` | Learner restates the point | control plane, card `kind=restate` | `restate` |
| `chapter_test` | Formal long-answer test | control plane, card `kind=chapter_test` | `chapter_test` |
| `module_summary` | Module passed; close-out card is pending acknowledgement | control plane + `module_summary` | `ack_summary` |
| `next_module` | Summary acknowledged; next module may start | control plane | `start_module` |

Only this table decides which state is current. Existing flags
(`review_handoff`, `pending_assess_kind`, `next_kp_required`, `explain_requested`,
`quiz_requested`) are **derived inputs** until they are folded into the snapshot,
not independent owners.

## 3. Transition table

| from | event | to | guard |
| --- | --- | --- | --- |
| `review_due` | quiz correct | `study_restate` or `mastered` by type | gate for type passes |
| `review_due` | quiz wrong | `wrong_reteach` | wrong recorded |
| `study_explain` | explain posted | `study_quiz` | card success only |
| `study_quiz` | correct | `study_restate` | quiz graded |
| `study_quiz` | wrong | `wrong_reteach` | wrong recorded |
| `wrong_reteach` | reteach posted | `micro_drill` | card success only |
| `micro_drill` | all points covered | `study_quiz` | covered == total |
| `study_restate` | assess pass | `mastered` | rubric pass |
| `study_restate` | assess fail | `study_explain` | rubric fail |
| `chapter_test` | assess pass | `module_summary` if module complete | all module KPs mastered |
| `chapter_test` | assess fail | `study_explain` | named weak point |
| `module_summary` | ack done/review/continue | `next_module` or `review_due` | ack persisted |
| `next_module` | module switched | `study_explain` | next module exists |

Any event not listed is illegal and must return the current `next_action`
without changing state.

## 4. Invariants

```text
1. A memory objective never requires explain.
2. A concept/design objective never receives mastery from a choice quiz alone.
3. A wrong answer enters wrong_reteach before another quiz.
4. No card is marked posted before its tool succeeds.
5. Non-next objective cannot receive a card in study.
6. module_summary is visible only in study, and only once per module after ack.
7. Stop, cancel, and failure end in a terminal turn status; never running.
8. A refusal returns {error, next_action}; the model must not guess.
9. Every action that can advance state has exactly one writer.
10. Frontend reads the snapshot; it does not infer a state from several fields.
```

## 5. Refusal shape

```json
{
  "ok": false,
  "code": "wrong_action_for_state",
  "message": "quiz is not allowed here",
  "next_action": "explain",
  "objective_id": "..."
}
```

The model gets `next_action` and one tool. It does not get a list of all tools
when the state admits only one.

## 6. Close-out card

```text
state_id = module_summary
trigger  = module complete + no pending question + micro covered
display  = study only, not acknowledged
actions  = done | review | continue
owner    = POST /progress/{id}/module-summary/action
```

`continue`, `review`, and `done` are API actions. They never send a chat
message and never call a model.

## 7. Context discipline

```text
Per round: read this file + docs/project-memory.md first.
Per round: one small slice, at most 2 source modules.
Per round: record changed files, test command, PASS/FAIL, next single step.
Do not paste a whole chapter, full transcript, or all history into context.
Only current snapshot, current objective, and needed source snippets.
NOT RUN is not PASS.
```

## 8. Current phase

```text
P0-P2: DONE
P4a: deterministic tests + UI journey
P4b: model journey found a real terminal bug
     quality contract rejects a quiz twice -> finish guard demanded a card
     -> CAPABILITY_FINISH_REJECTED
P4c: quiz_blocked terminal path added
P4d: quiz success no longer overwrites wrong_reteach
P4m: pending card auto-opens and counts as a mastery card.
P4n: pending-card acceptance PASS.
P4u: single-spec journey PASS for review -> wrong -> wrong_reteach (13.4s).
P4v: single-spec journey blocked by test fixture binding.
P4 variant practice is now a formal state.
- study_quiz allows practice; practice -> variant_practice
- variant_practice allows practice and quiz
- mastery_practice only runs when "practice" is allowed, and writes
  control_state=variant_practice with tx.touch()
- live refusal outside quiz state PASS (study_explain -> explain)
- control tests 26/26
P5 narrow mastery turn PASS live.
- review request produced exactly 1 tool call (mastery_quiz)
- turn completed, pending card visible
- previous same flow: 26 calls with exec/glob/read/grep/pwsh
- state surface + 1 call/round budget active
```

- review -> wrong -> wrong_reteach PASS in one spec
- extending to reteach -> micro fails before quiz: the deterministic tool
  process loads no path (DEEPTUTOR_HOME/PathService mismatch)
- core transitions already pass separately on the live session
- no business code changed; fixture rebuild needed
```

## 9. Next slice

```text
Replay the minimal model journey (review -> wrong -> reteach -> micro) and
check the blocked-quiz turn now ends gracefully instead of FINISH_REJECTED.
```


## 9b. Textbook corpus and lesson brief

```text
P6 corpus: PASS
- split files become documents/chapters/chunks
- base64 images stripped; chunks capped at 1200 chars
- real microbiology workspace: 2 docs, 773 chapters, 1359 chunks

P7 brief: PASS
- objective -> 3-8 excerpts across files/chapters
- full/partial/none + missing terms + file/line locations
- partial expands once (same chapter, neighbours, syllabus)

P8 injection and checks: PASS
- brief injected in study_explain / wrong_reteach / study_restate
- none: explicit "NO TEXTBOOK EVIDENCE", model-supplemented
- reteach structure check: definition/mechanism/example/confusion/exam
- explain prose marked when sections are missing
- choice answer must be supported by the brief
- corpus cache keyed by path + mtime + size

Tests: corpus 4/4, lesson brief 7/7, teaching structure 3/3,
control plane 31/31.
```

## 10. Non-goals

```text
No full rewrite.
No new question type or question bank page.
No model-owned state decisions.
No extra guard as a substitute for a transition rule.
No relaxed grading or skipped acceptance.
```
