# ADR 0011: The snapshot owns the current question card

- Status: accepted
- Date: 2026-11-26
- Scope: mastery question card projection

## Context

The mastery UI renders the open question card from the tool result stored in
`turn_events.tool_metadata.mastery_question`. The same question is also stored
in `mastery_paths.state_json.pending_question`. Editing one does not change the
other, so the page and the state can disagree.

## Decision

The server snapshot owns the **current** card.

```text
GET /api/mastery-paths/topics/{path_id}
-> control
-> pending_question  (when an open card exists)
```

`GET /api/mastery-paths/state` exposes `has_pending_question` but not the
projection. The `/topics` payload carries the public projection.

`turn_events` remains the audit log and the source for **historical** cards.
The UI uses `pending_question` for the open question; it falls back to the
event payload only for history that has no snapshot row.

`expected_answer` and `explanation` are never included in `pending_question`;
the public projection is produced by `public_pending_question`.

## Consequences

- A stale state DB can no longer disagree with the open card.
- Card history still renders from events.
- A card must pass the P1 schema before it can be projected.
- The UI migration is incremental: teach the UI to read `pending_question`, then
  switch the open card, then keep the event fallback for old turns.

## Rejected alternatives

- Make the event payload authoritative: the page cannot repair itself after a
  state change.
- Store two copies and sync them: that is the current drift.
- Expose `pending_question` directly: it leaks the answer key.
