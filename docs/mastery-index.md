# Mastery engineering index

Last verified: 2026-11-26, reports through `mastery-health`.

One page for the long-running mastery work. Read this before touching the
surface.

## Decisions

| ADR | Decision |
| --- | --- |
| 0010 | The journey is one explicit state machine |
| 0011 | The snapshot owns the current card |
| 0012 | Legacy non-choice review cards are retired on the next action |
| 0013 | The snapshot renders the open card; events render history |
| 0014 | Schema state is the migration ledger |
| 0015 | Submission replay returns the original turn |

## Scripts

| Script | Purpose |
| --- | --- |
| `scripts/verify_runtime_identity.py` | Python hash, backend import order, frontend build, optional schema ledger |
| `scripts/audit_mastery_cards.py` | Choice/options/key/placeholder drift and rendered payloads |
| `scripts/audit_turn_failures.py` | Failure codes, families, uncoded failures, time window, gates |
| `scripts/mastery_health.py` | One command: tests + identity + both audits |

## One command

```powershell
python scripts\mastery_health.py `
  --db "<workspace>\.deeptutor\data\user\workspace\learning\mastery\mastery.sqlite3" `
  --history "<workspace>\.deeptutor\data\user\chat_history.db"
```

Browser audit (needs a live session with an open card):

```powershell
$env:MASTERY_AUDIT_URL="http://127.0.0.1:3792/learning/mastery/<path>/sessions/<session>?dt_workspace=<ws>"
npx playwright test tests/mastery-card.audit.ts --project=ui-audit
```

## Invariants

```text
snapshot: control + pending_question
open card: rendered once, from the snapshot
history card: from turn_events
attempt: one interaction, one grade
content: choice needs >=2 options and an A-D key in labels
no placeholders, no short review cards
skip: one transaction, one revision, no-op when already skipped
identity: installed module, matching hash, build == installed, ledger step
```

## Phase status

```text
P0 single source of truth      done for the open card; history stays on events
P1 content contract            done: type/options/key/placeholder + UI guard
P2 idempotency                 answer carries the start-turn submission id
                               (verified at the card); replay not exercised;
                               skip is state-idempotent
P3 runtime identity            done: modules, frontend build, schema ledger
P4 test pyramid                unit + component + manual fault injection;
                               a browser E2E for the open card is still missing
P5 observability               done: card drift, failure taxonomy, health check
```

## Known gaps

```text
replay of one mastery answer is not exercised end-to-end
start_turn return-original branch has only reserve-level coverage
double-click E2E is not exercised
each workspace has historical orphan reservations; the test workspace's
latest one is the pre-fix double click, older ones are unexplained
```

Fixed on 2026-11-26 and re-verified:

```text
snapshot card now carries data-mastery-question-id (f318ac2b)
ADR 0013 no longer calls the history card read-only (f318ac2b)
--db without a value exits 2 (cff9f04d)
non-numeric --since-days/--max-failed exit 2 (79a45f4e)
health check with no database exits 2 and prints SKIP lines (1c47884f)
```

## What never counts as PASS

```text
source-only change
mocked-only path
fixture-only path
no card posted
raw i18n key or raw provider error shown
NOT RUN reported as PASS
```
