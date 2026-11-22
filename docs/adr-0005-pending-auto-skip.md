# ADR-0005: New quiz auto-drops the old card; the model may not skip on its own

- Status: accepted
- Date: 2026-11-22
- Scope: mastery quiz lifecycle

## Context

When an old question was still open, a model asked to continue sometimes
called:

```text
mastery_quiz -> mastery_skip_question -> mastery_quiz
```

The first quiz failed because a question was already open, the turn spent a
round on an error, and a later attempt could finish with only a skip and no
new question. `progress.pending_question` was not a reliable signal: the open
card lives in the active interaction store.

## Decision

`MasteryQuizTool` checks the active interaction, not just
`progress.pending_question`:

```text
active interaction exists
-> abandon_active_question(path)
-> reload progress
-> pose the new quiz
```

`mastery_skip_question` is allowed only when the learner used the card's own
Skip control (`mastery_card_skip` metadata). A model that calls skip on its
own gets a refusal telling it to use `mastery_quiz`, which performs the
internal cleanup.

## Consequences

- "Continue" with an old card produces one successful new quiz.
- The learner's explicit Skip still works and leaves no pending question.
- A model cannot silently abandon a card without a replacement.
- The first quiz may still fail for malformed options; that is a separate
  model-output issue, not the pending lifecycle.

## Alternatives rejected

- Let the model skip freely: it can leave the learner with no question.
- Re-present the old card: ignores the request to continue.
- Rely on `pending_question`: misses active interactions.
