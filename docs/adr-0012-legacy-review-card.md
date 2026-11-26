# ADR 0012: Legacy non-choice cards in review are retired on the next action

- Status: accepted
- Date: 2026-11-26
- Scope: review cards created before the choice contract

## Context

The review contract now requires `question_type='choice'` with options and an
A-D key. Older paths still hold `pending_question` rows with:

```text
question_type = short
options = []
```

A read (`GET /topics`) must not mutate learner progress, so the card cannot be
abandoned just because it was loaded. It also must not be answered as if it
were a valid review choice.

## Decision

Implementation status:

```text
1 invalid_reason marker: implemented
2 invalid-card UI: banner + "skip and re-pose" implemented;
  the card body still renders from the event payload until the P0 migration
3 lazy abandon on skip: not yet exercised on a legacy card
4 no mutation on GET: implemented
```

The decisions below are the target contract.

1. The snapshot exposes the legacy card with an `invalid_reason` marker when
   the session is in review and the card is not a choice.
2. The UI renders that card as an invalid card: no answer field, no submit;
   it offers "跳过并重出".
3. The next explicit learner action (skip or retry) abandons the interaction
   and lets the engine pose a new choice question.
4. No automatic mutation on GET, page load, or refresh.

## Consequences

- Reads stay side-effect free.
- A learner can still see why the old card is unusable.
- The invalid card cannot re-enter grading.
- Migration is lazy per card, not a bulk DB rewrite.

## Rejected alternatives

- Abandon on GET: violates the read-only state contract and surprises the
  learner.
- Treat short as free text in review: bypasses the review choice contract.
- Bulk delete old interactions: loses audit history and cannot distinguish
  valid study short cards.
