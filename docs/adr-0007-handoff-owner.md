# ADR 0007: mastery review handoff has one owner

## Context

The review→study handoff was stored in three places:

```text
session preferences: mastery_review_handoff
context metadata:    mastery_review_handoff
loop state:          review_handoff_pending / review_handoff_explained
```

The API mode switch, the `mastery_mode` tool, the request preparer, and
`mastery_quiz` each read or wrote a different copy. Two bugs followed:

- the API cleared the old card but the next turn still ran as `review`;
- a refused quiz left `quiz_requested` set, causing a retry loop and
  `CAPABILITY_FINISH_REJECTED`.

## Decision

Session preference `mastery_review_handoff` is the only durable owner.

```text
writer: capabilities/mastery/binding.py
  remember_review_handoff(session_id, pending)
  review_handoff_pending(session_id)

readers:
  request_preparer -> context metadata (derived, rebuilt every turn)
  mastery_quiz     -> review_handoff_pending()
```

`loop_state.review_handoff_pending` is a same-turn cache only. It is never the
source of truth and never survives the turn.

The API and the `mastery_mode` tool both call `remember_review_handoff`; neither
writes `mastery_review_handoff` directly. `mastery_explain` clears it through the
same function.

## Consequences

- One place to inspect when handoff misbehaves.
- The next turn cannot disagree with the API about the mode.
- A refused quiz still clears same-turn `quiz_requested`; that flag is not durable.
- Adding another mode transition must go through `binding.py`.

## Alternatives rejected

- Keep the three copies and synchronize them: this is the bug.
- Make loop state authoritative: it disappears at turn end, so the next turn
  would lose the handoff.
- Make context metadata authoritative: it is rebuilt from preferences anyway.
