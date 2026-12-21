# HANDOFF — mastery hardening, 2026-12-12

This repository is the source checkout for the DeepSteam / DeepTutor work.
The local workspace is being retired; this document is the handoff for the next
maintainer.

## Branch state at handoff

```text
branch: main
remote: https://github.com/johana425a/mult
local was ahead of origin/main by 321 commits
last local commit before handoff: cfce13d9 Serialize the browser card audit
```

The runtime, user data, test databases, reports, and installer artifacts were
never committed and are not part of this repository.

## What was being fixed

The work converged the Guided Learning / mastery path from a chat-first agent
surface into a learning system with explicit contracts:

```text
P0 single source of truth
P1 question/card schema contract
P2 answer replay idempotency
P3 runtime identity (modules, frontend build, schema ledger)
P4 contract / integration / browser / fault-injection tests
P5 observation: card drift, failure taxonomy, one-command health check
```

## Decisions (ADRs)

```text
docs/adr-0010-mastery-journey-state-machine.md
docs/adr-0011-card-payload-owner.md
docs/adr-0012-legacy-review-card.md
docs/adr-0013-open-card-owner.md
docs/adr-0014-schema-version.md
docs/adr-0015-submission-replay.md
```

Read these before changing the mastery surface. The short version:

- the journey is one explicit state machine;
- the snapshot owns the open card, `turn_events` only renders history;
- legacy non-choice review cards are retired on the next explicit action;
- schema state is the `mastery_schema_migrations` ledger;
- a submission id replay returns the original turn; failed/cancelled may retry.

## Key implementation points

### Open card

```text
MasteryStudy passes pendingQuestion.question_id to ChatMessageList
ChatMessageList suppresses the event card with the same id
MasteryStudy renders the snapshot card (data-testid=mastery-pending-fallback)
```

The fallback card carries `data-mastery-question-id`; the
`pendingAlreadyRendered` query excludes the fallback itself so it cannot hide
its own card.

### Content contract

```text
review mode requires question_type=choice
choice requires >= 2 options
expected_answer must be a single A-D label present in the option labels
placeholders are rejected
```

Implemented in `capabilities/mastery/tools.py`:
`review_card_contract_error`, `choice_shape_error`.

### Submission idempotency

```text
masteryAnswer / masterySkip now receive a client_submission_id
answerInFlightRef prevents a synchronous double click
SQLiteSessionStore.reserve_submission dedupes by client_submission_id
BEGIN IMMEDIATE + busy_timeout serializes the reserve
failed/cancelled turns may start a new turn; completed/running replay returns it
```

### Legacy cards

```text
review + non-choice pending gets invalid_reason=legacy_non_choice_review_card
UI shows "这张复习卡是旧格式，不能作答。 [跳过并重卡并继续]"
skip?mode=review resets control_state to review_due in the same transaction
```

## Maintenance scripts

```text
scripts/verify_runtime_identity.py   module path, hashes, frontend build, schema ledger
scripts/audit_mastery_cards.py       choice/options/key/placeholder drift
scripts/audit_turn_failures.py       failure codes, families, uncoded failures, gates
scripts/audit_attempt_idempotency.py orphan reservations, duplicate attempts
scripts/mastery_health.py            one command for tests + identity + audits
```

Run from the repository root with the packaged runtime Python:

```powershell
& "<DeepSteam>\runtime\python\python.exe" scripts\mastery_health.py `
  --db "<workspace>\.deeptutor\data\user\workspace\learning\mastery\mastery.sqlite3" `
  --history "<workspace>\.deeptutor\data\user\chat_history.db"
```

At handoff the health check passed:

```text
control tests                49
question contract tests      20
runtime identity             PASS
card drift                   PASS
idempotency                  PASS
failure taxonomy             PASS
```

## Browser checks

```text
tests/mastery-card.audit.ts
```

Requires a live session with an open card:

```powershell
$env:MASTERY_AUDIT_URL="http://127.0.0.1:3792/learning/mastery/<path>/sessions/<session>?dt_workspace=<ws>"
npx playwright test tests/mastery-card.audit.ts --project=ui-audit
```

Verified at handoff: the snapshot card stays visible for 10 seconds and the
current question id appears once.

## Known issues / residual risk

```text
1. A model that fails the question contract twice can end a turn without a card.
   The learner sees a reply with no question. A user-visible retry closure is
   still missing.
2. provider_rejected can still happen; the UI copy is Chinese and retry is
   disabled, but the turn is lost.
3. Historical orphan reservations exist in workspaces (2 in the tested ones).
   They do not block use; audit reports them.
4. The real microbiology workspace was used for manual verification and its
   learning state/preferences were changed. No backup is part of this repo.
5. HTTP/WebSocket concurrent replay was not exercised. Service-level replay,
   concurrency, cross-connection reserve, live lease, expired lease, CAS loss,
   soft-delete and double-click were covered by unit/integration/manual tests.
6. Browser-level double-click assertion via WS frame capture did not work
   (frames not observable as text); the DB evidence for double click was
   obtained by the error-test subagent instead.
```

## Test data policy

No `chat_history.db`, `mastery.sqlite3`, workspace content, reports, screenshots,
installer ZIPs, model settings, or credentials were committed. Restore a
workspace from the user's own backup before running the audits.

## Verification contract for future work

```text
PASS / FAIL / NOT RUN / BLOCKED only
source-only change is not evidence
runtime must be checked against the installed copy
a card that does not render is FAIL
raw i18n keys or raw provider errors shown to the learner are FAIL
NOT RUN is never PASS
```

## Cleanup performed at handoff

```text
removed the accidental "=ro" file
added this HANDOFF.md
committed all intended source/docs/tests
pushed main to origin
local project workspace was removed after the push
```

If the repository is resumed, start with:

```text
docs/mastery-index.md
docs/mastery-maintenance.md
docs/adr-0010..0015
scripts/mastery_health.py
```

## Update 2026-12-21 (r11.7)

Known issues 1 and 2 above are addressed in source:

1. A model that fails the question contract twice no longer ends the turn
   without a card. `post_fallback_quiz` repairs the card or reuses an earlier
   one, and `settle_finish` delivers it (`capabilities/mastery/loop.py`,
   `tools.py`; tests in `tests/r11/test_mastery_card_recovery.py`).
2. `provider_rejected` gets one repaired retry and otherwise ends retryable
   with calm copy (`services/llm/turn_recovery.py`; `tests/test_turn_recovery.py`).

Both are fixture-level evidence only. The installed bundle, real providers and
the browser journey still need the `错误测试` acceptance run.
