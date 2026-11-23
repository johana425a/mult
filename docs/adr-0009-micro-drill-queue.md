# ADR 0009: micro-drill coverage queue

## Context

A qualitative answer can miss several rubric points. The assess card exposes
`drill_point` (singular); “只补这个错点” therefore drills one point and leaves
the rest unaddressed with no progress record.

## Decision

`mastery_assess` writes every wrong/partial rubric point into a durable queue:

```text
micro_drill_queue: [
  { point_id, point, priority, covered }
]
```

The queue lives in `LearningProgress`; it is practice state, not mastery state.

- `mastery_micro_drill` takes the first uncovered point and returns one practice
  card.
- `mastery_micro_drill_result` marks that point covered; it must not write
  mastery, pending, focus, or review.
- The card shows `1/N`; after the last point it shows a coverage summary.
- Priority order: definition/concept, mechanism/causality, calculation,
  expression/omission.
- Legacy `drill_point` / `drill_question` stay readable; they seed a one-item
  queue when the new list is absent.

## Consequences

- Coverage is explicit and resumable across turns.
- One card per turn remains the rule; the queue advances instead of batching.
- A future migration can drop `drill_point` once old state ages out.

## Alternatives rejected

- Put several questions in one card: one submit button, poor mobile layout, no
  per-point state.
- Let the model choose a point each turn: it can repeat or skip.
- Store the queue in loop state: it disappears at turn end.
