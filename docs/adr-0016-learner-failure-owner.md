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
   `components/chat/use-chat-sessions.ts`, because it is a separate app. Its
   one silent retry (`components/chat/classroom-retry.ts`) runs only for a
   transient failure that put nothing on screen and before the server accepted
   the request.
6. The installed r11.6 bundle gets the toast removal through the v10 layer of
   `scripts/patch_chat_controls.py`; the silent retry needs a frontend build.
7. Backend contract: `metadata.cause_code` (terminal turn errors and
   `protocol_error`) decides the kind before `error_code`, the admission
   reason (`rejection_reason`, from `protocol_error.metadata.reason`) and any
   prose; prose sniffing stays only for older servers. A generic code
   (`internal_error`, `rejected`, ...) yields to a specific code in the prose.
   Named causes: `execution_source_context_changed` → source_changed,
   `mastery_binding_changed` → topic_changed (never retried silently: the
   learner chose the new topic; the next send uses it),
   `capability_finish_rejected` → incomplete, `surface_tool_unavailable` →
   tool_unavailable (retried once only when the server says retryable),
   `harness_unavailable` → busy, `input_required` → input_required.
   `model_rate_or_quota_limit` is busy unless the server marks it
   non-retryable or names a quota, then usage_limit.
8. Outside a turn, a failed learner action (load, save, open, upload, ...)
   shows `learnerActionErrorText` / `calmActionError` (lib/learner-copy.ts),
   never `error.message`; a message written for the learner is thrown as
   `LearnerFacingError`. `ToastViewport` passes every toast through
   `calmToast`, so an "error" toast is drawn calm and raw text is replaced
   whichever caller emitted it. Model/connection setup panels keep their
   diagnostics.
9. `lib/chat-send-guard.ts` drops the second copy of a send or Regenerate
   that arrives before React re-renders (double click), and never holds back
   a send after the first copy's turn ended. Offline failures wait for the
   browser's `online` event for their one silent retry.

## Consequences

- New backend codes are added to `CODE_KINDS` only; `tests/learner-failure.test.mjs`
  fails if a `TurnFailureCode` in the generated protocol has no kind.
- The superseded `turnErrorKey` and the connection-error toasts are deleted.

## Tests

`node --test tests/learner-failure.test.mjs tests/chat-user-journeys.test.mjs
tests/classroom-retry.test.mjs`,
`python -I -B tests/test_patch_chat_calm_failures.py`, and the updated vitest
specs `tests/chat-submission-clock.spec.tsx` and
`tests/chat/ChatWorkspace.smoke.spec.tsx` in the web package.
