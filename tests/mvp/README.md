# MVP test platform

Scope: user journeys + state consistency, not "is the explanation good".

## Run the smoke layer

```powershell
python tests\mvp\test_smoke.py
```

## Check review→study

```powershell
python tests\mvp\check_handoff.py `
  --workspace "D:\path\to\test-workspace" `
  --session "unified_..."
```

Exit code 0 means:

```text
mode=study
review handoff cleared
first knowledge tool=explain
no quiz before explain
pending=None
```

The checker is read-only; it never changes a session or mastery path.

## Check a skipped question

```powershell
python tests\mvp\check_pending.py `
  --workspace "D:\path\to\test-workspace" `
  --session "unified_..."
```

Exit code 0 means:

```text
mastery_skip_question ran
pending_question=None
```

## Check persisted state

```powershell
python tests\mvp\check_persisted_state.py `
  --workspace "D:\path\to\test-workspace" `
  --session "unified_..." --delay 1
```

Exit code 0 means these are unchanged across the reload window:

```text
pending
focus
revision
mode
mastered count
```

Uses only the standard library. Override the backend with:

```text
DEEPSTEAM_BASE_URL=http://127.0.0.1:8011
```

## Layers

```text
L0 unit        policy, cache key, serializer
L1 API/DB      status, quiz, grade, skip, mode, handoff, hint, token A/B
L2 browser     Playwright journeys (added after the three slices pass)
L3 visual      screenshot / layout / a11y
L4 canary      nightly real-model sample
```

## First three slices

1. **review → study**
   - fixture has a review pending;
   - switch mode;
   - old pending is gone;
   - first knowledge tool is `mastery_explain`;
   - `mastery_quiz` did not run.
2. **pending unanswered**
   - skip;
   - `pending_question` is empty;
   - the next turn can proceed.
3. **refresh persistence**
   - answer or skip;
   - reload;
   - `pending` / `mastery` / `path_revision` still match.

## State oracle

Read, never write:

```text
sessions.preferences_json
turn_events.tool_call sequence
mastery_paths.state_json
```

## Rules

```text
fixtures are labelled as fixtures
a partial run is reported as partial
no business-code edits during verification
only the disposable test workspace
```
