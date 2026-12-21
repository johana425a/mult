# ADR 0016: One owner for what a learner sees when a turn fails

- Status: proposed
- Date: 2026-12-21
- Scope: chat, guided learning (mastery), reading, book and partner chats; OpenMAIC classroom dialogue

## Context

A failed turn reached the learner through several unrelated paths: a raw
substring match on server prose in `ChatMessageList` (`turnErrorKey`), red
error toasts from `ChatStateAdapter` on a dropped socket or unreachable server,
`error.message` relayed from session/mode/model requests, and `Error: …` text
in the OpenMAIC classroom. Codes such as `CAPABILITY_FINISH_REJECTED`,
`MASTERY_BINDING_CHANGED` or a provider's English log sentence could be shown,
and a start that never received a turn id kept the composer in "answering".

## Decision

1. `upstream/DeepTutor/web/lib/learner-failure.ts` is the single owner of the
   mapping from backend failure codes (`metadata.error_code`, protocol
   `metadata.reason`, code prefixes in server prose) to a learner kind, and of
   the zh/en copy for that kind. The copy lives in the module, not in locale
   catalogs, so a missing key can never be displayed. No other module maps
   codes to text.
2. `upstream/DeepTutor/web/lib/turn-recovery-policy.ts` owns the decision to
   retry once silently and to release a stalled start. `ChatStateAdapter`
   executes it through the existing Resend path (`resendLastMessage` →
   `decideFailedTurnReplay` → regenerate or resend with the original
   `client_submission_id`), so ADR 0015 idempotency covers every retry.
3. A silent retry happens at most once per request snapshot and once per
   conversation per minute, only for failures seen live (never on opening an
   old failed conversation), never when part of the answer is on screen
   (partial answers are kept), never after Stop, never while a question card
   waits, and never when the server said `retryable: false`.
4. A failure that is not recovered ends in one calm inline line with a retry
   action where one exists. Chat failure paths show no error toasts.
5. OpenMAIC keeps its own small owner, `learnerChatErrorMessage` in
   `components/chat/use-chat-sessions.ts`, because it is a separate app.
6. The installed r11.6 bundle gets the toast removal through the v10 layer of
   `scripts/patch_chat_controls.py`; the silent retry needs a frontend build.

## Consequences

- New backend codes are added to `CODE_KINDS` only; `tests/learner-failure.test.mjs`
  fails if a `TurnFailureCode` in the generated protocol has no kind.
- The superseded `turnErrorKey` and the connection-error toasts are deleted.

## Tests

`node --test tests/learner-failure.test.mjs`,
`python -I -B tests/test_patch_chat_calm_failures.py`, and the updated vitest
specs `tests/chat-submission-clock.spec.tsx` and
`tests/chat/ChatWorkspace.smoke.spec.tsx` in the web package.
