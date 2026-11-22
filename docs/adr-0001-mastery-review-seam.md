# ADR 0001: One seam for starting a mastery review

- Status: accepted
- Date: 2026-11-21
- Applies to: `web/lib/mastery-review-start.ts`

## Context

Starting a review used to exist in several places:

- the mastery page's `startReview`;
- `ReviewTrail`'s button handler;
- two pending-prompt consumers;
- two storage keys (`mastery_opening`, `mastery_path`);
- direct URL, draft, focus, and session writes from UI code.

The result was duplicated prompts, old-session reuse, wrong objectives, and
fixes that looked correct in source but never reached the running bundle.

## Decision

`startMasteryReview({ pathId, objectiveId, objectiveName, workspaceId })` is the
only entry point for starting a mastery review. It owns this ordering:

```text
opening prompt
→ clear stale pending question
→ pin review focus
→ navigate to a fresh review draft
```

`workspaceId` lets a review card that belongs to another workspace use that
workspace's route, focus, and skip calls instead of the active one.

Callers know only the inputs. The module exposes optional `ports` so the
ordering can be tested without a browser, network, or live model.

Chat sending itself stays inside `ChatStateAdapter.sendMessage`. The page and
the review module do not call it directly; they hand off through the opening
prompt and the fresh draft, which is the existing chat contract.

## Consequences

- A second review implementation is a defect, not a style issue.
- Tests assert `prompt → skip → focus → navigate`, one navigation per click.
- A build must prove the served chunk contains the new module; source alone is
  not evidence.
- `scripts/verify_frontend_sync.py` checks the critical seam files before a
  build.

## Alternatives rejected

- Keep the logic in `page.tsx` and `ReviewTrail` separately: already caused
  divergence.
- Add a second pending-prompt key: already caused duplicate sends.
- Let the page create sessions with bare URLs: already resumed the previous
  session instead of a fresh draft.
