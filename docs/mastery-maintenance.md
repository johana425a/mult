# Mastery maintenance runbook

This is the operating loop for the mastery surface. It is not a feature
roadmap; it is what must run after every change and on a fixed cadence.

## One command

```powershell
& "E:\TEST\DeepSteam\runtime\python\python.exe" scripts\mastery_health.py `
  --db "<workspace>\.deeptutor\data\user\workspace\learning\mastery\mastery.sqlite3" `
  --history "<workspace>\.deeptutor\data\user\chat_history.db"
```

Runs control tests, question-contract tests, runtime identity, card drift, and
the 7-day failure taxonomy. Any failed step exits 1.

## Every change

```text
1. Read docs/adr-*.md and docs/project-memory.md
2. Change one seam
3. Add or update a contract test
4. Sync runtime
5. Run unit tests
6. Run a real turn when the seam is user-visible
7. Record model_calls, tokens, tool_calls, card_posted
8. Hand acceptance to the 错误测试 subagent
9. Commit after PASS, never on NOT RUN
```

Commands:

```powershell
$env:PYTHONPATH="E:\TEST\_github_mult\upstream\DeepTutor"
& "E:\TEST\DeepSteam\runtime\python\python.exe" tests\r11\test_control_plane.py
& "E:\TEST\DeepSteam\runtime\python\python.exe" tests\r11\test_question_contract.py
& "E:\TEST\DeepSteam\runtime\python\python.exe" scripts\verify_runtime_identity.py
```

The identity check defaults to strict backend order. Use `--no-strict` only
when deliberately diagnosing an import path.

## Every week

```text
1. Card drift audit on the active workspaces
2. Failure taxonomy counts
3. Runtime identity spot check
4. Token and tool-call P95
5. Review the latest 错误测试 reports for NOT RUN items
```

Audit card drift:

```powershell
& "E:\TEST\DeepSteam\runtime\python\python.exe" `
  scripts\audit_mastery_cards.py `
  "<workspace>\.deeptutor\data\user\workspace\learning\mastery\mastery.sqlite3" `
  "<workspace>\.deeptutor\data\user\chat_history.db"
```

Audit failure taxonomy:

```powershell
& "E:\TEST\DeepSteam\runtime\python\python.exe" `
  scripts\audit_turn_failures.py `
  "<workspace>\.deeptutor\data\user\chat_history.db" `
  --since-days 7 --max-failed 0
```

Audit idempotency:

```powershell
& "E:\TEST\DeepSteam\runtime\python\python.exe" `
  scripts\audit_attempt_idempotency.py `
  "<workspace>\.deeptutor\data\user\chat_history.db" `
  "<workspace>\.deeptutor\data\user\workspace\learning\mastery\mastery.sqlite3"
```

`orphan_submissions` above zero means a reservation never got a turn. It is
reported, not auto-deleted.

`--fail-on CODE` turns a specific code (or its mapped family) into a gate.

Read:

```text
choice_without_options
placeholder_keys
non_choice_pending
card_payload_choice_without_options
card_payload_placeholders
historical_short_payloads
scanned_* counters
history_status
```

A zero is meaningful only when `scanned_*` is non-zero and
`history_status=scanned`.

## Every month

```text
1. Architecture review against ADR 0010/0011/0012
2. Migration and rollback rehearsal
3. Dead code and duplicate-owner removal
4. Test coverage gaps: contract, API, E2E, fault injection
5. Remove or resolve stale NOT RUN entries
```

Rollback rehearsal:

```powershell
Copy-Item "<workspace>\...\mastery.sqlite3" "<workspace>\...\mastery.sqlite3.bak"
& "E:\TEST\DeepSteam\runtime\python\python.exe" scripts\verify_runtime_identity.py `
  --db "<workspace>\...\mastery.sqlite3"
& "E:\TEST\DeepSteam\runtime\python\python.exe" scripts\audit_mastery_cards.py `
  "<workspace>\...\mastery.sqlite3" "<workspace>\...\chat_history.db"
# restore the .bak and run both again; the ledger must be unchanged
```

## Invariants

```text
one session snapshot
one current card payload
one attempt per submission
one execution entry
schema validation before persistence
idempotent skip and answer paths
runtime identity checked against installed copies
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

## Current gaps

```text
UI still renders the current card from turn_events;
the snapshot migration is decided but not implemented.
Frontend build identity and DB migration version are not yet in the
runtime identity script.
```
