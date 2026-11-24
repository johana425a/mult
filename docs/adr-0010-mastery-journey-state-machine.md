# ADR 0010: The mastery journey is one explicit state machine

- Status: accepted
- Date: 2026-11-24
- Scope: mastery study, review, wrong-answer repair, micro drill, restate, chapter test

## Context

The learner's daily journey is fixed:

```text
首页 → 个性化学习 →「该做的事：复习到期」或「精通之路知识点」
→ 先复习，后学习
→ 讲解 → 一道选择题 → 判分
→ 答错：立即讲解 → 错点补救 1/6→6/6 → 再练
→ 复述题
→ 小章结束：正式问答题
→ 看板：掌握度 / 下次复习 / 当前步骤
→ 完成一小章结束
```

Repeated regressions came from the same state being written by several owners:
`loop.py` marked an explanation as requested before the tool ran; review-mode
refusal then blocked the study-mode retry and the turn failed with
`CAPABILITY_FINISH_REJECTED`. Similar duplication existed between structured
feedback and the legacy remediation prompt, and between URL, chat route, and
session storage for diagnostics.

## Decision

The journey has one explicit state machine. A state is persisted or derived in
exactly one owner; a card is marked posted only after its tool succeeds.

### States

| State | Meaning | Owner |
| --- | --- | --- |
| `review_due` | A due knowledge point is waiting to be re-tested | `mastery_status.next` |
| `study_explain` | New material must be taught before any grading | `MasteryExplainTool` |
| `study_quiz` | One choice question is open | `MasteryQuizTool` + `PendingQuestion` |
| `wrong_reteach` | The last answer was wrong; teach before retry | `MasteryReteachTool` |
| `micro_drill` | Wrong-point queue is being cleared | `MasteryMicroDrillTool` / `MasteryMicroDrillResultTool` |
| `study_restate` | Learner restates the point in their own words | `MasteryExplainTool` (`kind=restate`) + `MasteryAssessTool` |
| `chapter_test` | Formal long-answer test at chapter end | `MasteryExplainTool` (`kind=chapter_test`) + `MasteryAssessTool` |
| `mastered` | Gate passed; schedule next review | `MasteryGradeTool` / `MasteryAssessTool` |

### Transitions

```text
review_due --quiz correct--> mastered
review_due --quiz wrong----> wrong_reteach
study_explain --card posted--> study_quiz
study_quiz --correct--------> study_restate
study_quiz --wrong----------> wrong_reteach
wrong_reteach --card posted-> micro_drill
micro_drill --covered N/N---> study_quiz (retry)
study_quiz --correct--------> study_restate
study_restate --pass--------> mastered
study_restate --fail--------> study_explain
chapter_test --pass----------> chapter_done
chapter_test --fail----------> study_explain (named point)
mastered --------------------> next due date
```

### Guards

```text
1. No grading before a teaching card in study. A refused teaching call must not
   set any "posted" flag.
2. Any wrong answer enters wrong_reteach before another quiz.
3. A card tool may set explain_requested / quiz_requested only after success.
4. One card per turn. Duplicate explain calls replay the posted payload.
5. Micro drill submission must carry point_id; covered points are skipped.
6. Chapter test is long-answer with an explicit rubric; no fill-in-the-blank.
```

### Single-owner map

```text
mode            capabilities/mastery/binding.py + mastery_mode
explain state   MasteryExplainTool (loop.py only assembles kwargs)
quiz state      MasteryQuizTool + PendingQuestion
grade           MasteryGradeTool
reteach         MasteryReteachTool
micro           MasteryMicroDrillTool / MasteryMicroDrillResultTool
restate         MasteryExplainTool kind=restate + MasteryAssessTool
chapter test    MasteryExplainTool kind=chapter_test + MasteryAssessTool
finish guard    capabilities/mastery/loop.py (reads state, never invents it)
board           learning dashboard reads path state; no write path
```

## Consequences

- The finish guard can no longer demand a card that a refused call never posted.
- Review→study retries are allowed.
- A repeated card call is idempotent and returns the same payload.
- The board has no separate mastery copy; it renders path state.
- A regression test must walk the whole journey, not one card.

## Rejected alternatives

- Keep pre-marking calls and special-case every refusal: the flag graph keeps
  growing and the next mode adds another leak.
- Let the model decide the next state in prose: unverifiable and non-idempotent.
- Put mastery numbers in a second board store: the two copies drift.
