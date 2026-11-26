# ADR 0013: The snapshot renders the open card; events render history

- Status: accepted
- Date: 2026-11-26
- Scope: mastery question card rendering
- Supersedes: the UI migration clause of ADR 0011

## Context

`MasteryStudy` already has a snapshot fallback: when `topic.pending_question`
exists and no DOM card for that id is present, it renders the snapshot card.
When the event card is present, the event card wins. That makes the event
payload the primary source and the snapshot a fallback, which contradicts
ADR 0011.

## Decision

1. The **open** card is rendered from `topic.pending_question`.
2. The event card for the same `question_id` is suppressed, so the question is
   never shown twice.
3. Event cards for other ids remain as history.
4. If the snapshot has no open card, the event card for the last turn remains
   visible as a read-only historical card.
5. Invalid legacy cards keep the `invalid_reason` banner and the skip action.

## Mechanism

```text
MasteryStudy
  -> passes currentQuestionId to ChatMessageList
  -> always renders the snapshot card when pending_question exists

ChatMessageList
  -> skips a mastery card whose id == currentQuestionId
  -> keeps every other card
```

## Consequences

- The open card follows one source.
- Historical cards remain readable.
- A duplicate is impossible by id.
- The event payload is no longer the authority for the open card.
- Tests must cover: same id suppressed, different id kept, no snapshot keeps
  the event card.

## Rejected alternatives

- Render both and hide one with CSS: two sources still disagree in the DOM.
- Delete event cards for the current id: history loses the trace.
- Keep events primary: the state and the page drift again.
