# Project memory

Last updated: 2026-11-23

This file holds durable context that should survive a new session. Keep it short:
stable preferences, commands, and decisions. Put current bugs in the tracker or
the latest test report, not here.

## How the learner works

- Wants the actual result, not a plan or a refusal.
- Confirms before a Git commit; do not push unless explicitly asked.
- Wants evidence from the running bundle, API, DB, and browser, not source-only claims.
- Tests are delegated to the `错误测试` subagent using the `error-test` skill.
- Partial coverage must be reported as `NOT RUN` or `PARTIAL`; never as `PASS`.
- Test workspaces are disposable; never modify real learning data to make a test pass.

## Product shape

```text
DeepSteam desktop app
  Next.js frontend on 3792
  DeepTutor backend on 8011
  mastery_path capability
  session metadata in preferences_json
  mastery state in mastery.sqlite3
  chat history in chat_history.db
```

## Commands

```powershell
# fast dev loop
powershell -File E:\TEST\DeepSteam\scripts\dev_refresh.ps1 -Restart

# pre-commit gate
powershell -File E:\TEST\_github_mult\scripts\smoke_gate.ps1

# test workspace reset
python E:\TEST\_github_mult\scripts\reset_test_workspace.py `
  --workspace "E:\DeepSeek Harness\work area\生物学习资料\测试用文件"

# token usage
python E:\TEST\_github_mult\scripts\token_usage_report.py --top 10
```

## Durable decisions

- `mastery_status` compact: modules are summaries; only the current module carries KPs.
- `ask-hint` cache key: path + kp:anchor + progress.version + prompt_version.
- Review→study hands off with `mastery_review_handoff`; study must explain before quiz.
- Main journey: `首页 → 个性化学习 → 复习到期/精通之路 → 复习 → 学习 → 讲解 → 选择题 → 判分 → 答错讲解 → micro → 复述 → 小章问答 → 看板`. See `docs/adr-0010-mastery-journey-state-machine.md`.
- Cards may be marked posted only after the tool succeeds; `loop.py` assembles kwargs and never invents posted state.
- No fill-in-the-blank type. Long answers use explicit rubrics.
- A refused quiz clears `quiz_requested` so the finish guard does not loop.
- Playwright uses system Edge when the bundled Chromium is absent.
- `AGENTS.md` is the rule layer; `docs/error-test-protocol.md` is the test procedure.

## Where to look

```text
docs/adr-*.md                     decision records
docs/error-test-protocol.md       acceptance procedure
docs/failure-taxonomy.md          P1/P2/P3
docs/release-workflow.md          fast loop vs installer
tests/mvp/                        API/DB checkers
C:\Users\jzl\.dsh\skills\error-test\SKILL.md
```
