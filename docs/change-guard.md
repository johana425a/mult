# Change guard

Purpose: stop a sequence of small fixes from becoming a pile of patches.

## Before writing code

Answer these three questions in the task or commit message:

```text
Who owns this behavior now?
How many modules will change?
Which test locks the contract?
```

If the answer is "several owners" or "more than two modules", write a short ADR
first. The ADR does not need to be long; it needs to name the single owner.

## Rules

1. **One behavior, one owner.** A mode, handoff flag, pending question, or scroll
   position has exactly one writer. Readers may be many; writers are one.
2. **No parallel state.** Do not mirror the same fact into session preferences,
   context metadata, and loop state unless one is explicitly derived and rebuilt.
3. **A patch must delete its predecessor.** When replacing a branch, field, or
   helper, remove the old path in the same change. Dead fallbacks are future bugs.
4. **Every fix gets a contract test.** The test asserts the public behavior, not a
   private helper. If no test is possible, say why in the report.
5. **Cross-cutting changes need an ADR.** More than two source modules, or a new
   persistent state, requires `docs/adr-*.md`.
6. **No ad-hoc scripts in the repo.** Throwaway probes belong in `tests/artifacts/`
   (ignored) or the terminal, not `tests/mvp/`.
7. **Refactor budget.** After every five behavior changes, spend one pass merging
   duplicates, deleting dead fields, and adding missing contract tests.

## Mechanical guard

`scripts/change_guard.py` enforces two things for staged changes:

1. source files changed, but no test file changed → FAIL;
2. more than three source files and no ADR → FAIL.

```powershell
python scripts\change_guard.py --staged
```

Override only with a written reason:

```powershell
python scripts\change_guard.py --staged --allow-no-test "copy-only change"
python scripts\change_guard.py --staged --allow-multi "mechanical rename, no behavior change"
```

## Review question

At the end of a change, ask:

```text
If a new agent reads only the code, can it tell which module owns this behavior?
```

If not, the change is not finished.
