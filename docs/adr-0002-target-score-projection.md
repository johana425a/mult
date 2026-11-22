# ADR-0002: Target-score projection instead of one uniform gate

- Status: accepted
- Date: 2026-11-22
- Scope: mastery planning

## Context

The mastery gate used one requirement for every objective:

```text
MEMORY / PROCEDURE -> mastery >= 0.9
CONCEPT / DESIGN   -> one qualitative pass
```

A learner targeting 100/150 was still asked to master all 72 objectives to
the same depth. The gate was correct per objective, but the planner had no
notion of "enough for this exam target".

## Decision

Keep the per-type mastery gate unchanged. Add a separate exam projection:

```text
target_score
score_buffer
score_max = 150
exam_weights[kp]
required_depth[kp] = mastery | standard | awareness
predicted_score = weighted mastery average * score_max
stop_at = min(score_max, target_score + score_buffer)
target_reached = predicted_score >= stop_at
```

Review planning uses `target_reached` to stop adding compulsory reviews and
keeps only recent failures. `awareness` objectives are excluded from the
normal due queue unless they have an unresolved error.

## Consequences

- The gate still decides whether one objective is mastered.
- The projection decides when a review sitting has done enough.
- `predicted_score` is not a calibrated exam prediction; it must not be
  presented as a real score forecast.
- `target = 0` is rendered as "maintenance only", not "67.6 / 0".

## Alternatives rejected

- Lower every gate to 0.6: makes every objective half-learned.
- Stop after a fixed number of objectives: ignores exam weight and errors.
- Use real exam scores without calibration: false precision.
