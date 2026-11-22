# ADR-0003: Sessions are learning/review batches under a goal

- Status: accepted
- Date: 2026-11-22
- Scope: mastery sessions and sidebar

## Context

Every `Start review` created a fresh draft, but sessions had no goal,
objective, kind, or batch metadata. The sidebar filled with:

```text
New conversation
New conversation
New conversation
```

Users could not tell which target a conversation belonged to, and old
sessions were re-used or merged by accident.

## Decision

Store metadata in the existing session `preferences_json`; no schema change:

```text
mastery_goal_id
mastery_kind            study | review
mastery_objective_id
mastery_group_id        goal:objective
mastery_created_reason  start_review | opening | user_new
```

`PUT /topics/{path}/sessions/{session}/context` writes the fields. A generic
`New conversation` title is replaced by the objective name. The sidebar groups
by `group_id`, shows at most three sessions per group, and expands on demand.

`startMasteryReview` puts `mode=review`, `objective_id`, `objective_name`, and
`created_reason=start_review` on the draft URL; `MasteryStudy` uses those
parameters instead of guessing from old focus state.

## Consequences

- Review drafts land in the correct goal/objective group on the first try.
- Answering a pending question reuses its session.
- Old sessions with no metadata stay under the goal-level group and are
  labelled "Historical session", never deleted.
- Group history can grow; the three-row fold keeps it readable.
- Stale `running` sessions older than 600 seconds are reported as `idle`.

## Alternatives rejected

- New database columns: requires migration for every existing workspace.
- Group only by title: titles are not stable and cannot identify a goal.
- Hide old sessions: loses history and breaks resumption.
