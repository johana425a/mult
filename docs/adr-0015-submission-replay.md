# ADR 0015: Submission replay returns the original turn

- Status: accepted
- Date: 2026-11-26
- Scope: chat history and mastery answer replay

## Context

`client_submission_id` is the turn-level idempotency key. The store reserves it
before the turn is created and can resolve it back to the original row. Two
paths exist: a replay after success, and a double click before the first turn
row is visible.

## Decision

1. `turn_submissions.client_submission_id` is the key.
2. The request digest covers the payload except session/workspace identity.
   A different digest with the same id is a hard error, not a new turn.
3. A replay of a `completed` or `running` turn returns the original turn.
4. A replay of a `failed` or `cancelled` turn is allowed to start a new turn;
   that is retry semantics, not duplicate submission.
5. A concurrent second request that hits `ActiveTurnConflict` re-reads the
   submission. Only a lease whose owner is gone may be reclaimed; a live lease
   returns the conflict.
6. The frontend sends one submission id per user action and keeps the submit
   control disabled while in flight.

## Consequences

- The same id cannot silently create a second turn.
- A failed turn can be retried without inventing a new identity.
- The digest guard is what prevents "same id, different request" collisions.
- Tests must distinguish replay (same id) from retry (failed/cancelled).

## Rejected alternatives

- Deduplicate in `mastery_grade`: too late, the turn already ran.
- Compare message text instead of an id: collisions and edited text.
- Always start a new turn: duplicate grades and duplicate cards.
