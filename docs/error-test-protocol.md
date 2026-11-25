# Error-test protocol

- Status: active
- Applies to: `error-test` subagent and any manual verification
- Test workspace: the disposable workspace named in the task, never a real learner workspace

## Rule

Do not write "passed" for a partial result. A report states exactly which paths ran,
which did not, and whether any state was constructed.

## 0. Runtime identity

Before touching the UI, prove the running process is using the files that were
changed.

For every patched Python module, print the loaded path:

```powershell
python -c "import integration.harness_turn as m; print(m.__file__)"
python -c "import deeptutor.capabilities.mastery.tools as m; print(m.__file__)"
```

For frontend work, record both:

```text
source root: .\upstream\DeepTutor\web
build output / runtime static directory
```

Then confirm:

```text
loaded module path == patched path
built bundle contains the changed component and locale keys
```

If either check fails, report `BLOCKED`; do not run the journey and do not claim
a source-only pass.

## 1. Confirm the environment

Before acting, record:

```text
version
workspace id / path
session / draft id
pending / focus / mastery revision
```

Stop if any of these differ from the task.

## 2. Reproduce through the real path

Use the UI first:

- open the page
- click the real control
- type and submit an answer
- use only-this-point / continue / skip
- refresh
- switch session
- restart the backend when persistence is in scope

Record URL, session/draft, turn ids, user text, and tool order.

## 3. Read evidence layers

### UI

- first screen visibility
- blank / overlap / jumping
- disabled or dead controls
- "not sent" / "generation failed"

### API and tool payload

- raw `mastery_status`
- byte size
- `next` / `pending` / `cohort`
- tool call order

### Database

- `mastery.sqlite3`: pending, focus, mastery
- `chat_history.db`: turns and tool events
- session metadata

### Runtime

- `window.scrollY`
- `[data-chat-scroll-root].scrollTop`
- bounding rects
- console and 4xx/5xx

### Turn budget

From `turn_events` for the same turn, record:

```text
model_calls
prompt_tokens
completion_tokens
total_tokens
tool_calls
card_posted (mastery_quiz / mastery_explain)
```

Rules:

```text
UI copy, progress, error mapping, or summaries must not add a model call.
A mastery turn above 60,000 prompt tokens is a performance defect.
A teaching turn that ends without its card is FAIL.
```

## 4. Cover normal and edge paths

At minimum consider:

```text
correct answer
wrong answer
empty answer
very short answer
skip
continue
refresh
session switch
revision change
process restart
stale running
double click / repeated submit
target score reached
light review after target
restate then assess
prose-only A-D question
raw i18n key / fallback failure text
history above 300K tokens
```

Mark each as run or not run.

## 5. Stop on failure

If round 1 passes and round 2 fails, report `1/2`, not `3/3`.
Do not fabricate later rounds to make a sequence look complete.

## 6. Keep evidence

Prefer:

- screenshot
- URL
- turn id
- payload bytes
- tool sequence
- element position and size
- DB fields

This separates "not rendered" from "rendered but scrolled away".

## 6b. Browser journey with Playwright

Use the existing browser suite when the finding is a real user journey, not a
pure state check.

Working directory:

```text
.\upstream\DeepTutor\web
```

Run one journey:

```powershell
$env:MASTERY_HANDOFF_URL = "http://127.0.0.1:3000/learning/mastery/..."
node node_modules\@playwright\test\cli.js test `
  --project=ui-audit `
  tests/e2e/mastery-handoff.audit.ts
```

Rules:

```text
a skipped test means "not run", never "passed"
capture trace and screenshot on failure
assert the same state in API/DB after the click
if the selector is missing, report it; do not fall back to text matching
```

The brief given to `error-test` must name the URL, the spec file, the expected
tool sequence, and the artifact directory.


## 7. Write the report

Directory:

```text
.\reports\
```

Name:

```text
YYYY-MM-DD-HHmm-topic-version.md
```

Sections:

```text
结论
实际流程
证据
通过项 / 失败项
最高缺陷
建议
覆盖缺口
```

Then update the report README, compute SHA256, and send the path and hash to the parent.

## 8. Boundaries

```text
only the disposable test workspace
no business-code edits during verification
no deletion of real learning data
constructed state is labelled as fixture, never as natural behavior
every fixture mutation recorded and restored before the report
```

Fixture ledger fields:

```text
path_id
session_id
target_score
control_state
focus_objective_id
session mode
restored: yes/no
```

## 9. Known limitation

This is black-box end-to-end plus API/DB inspection and source localization, not a
full regression platform. Reports may have single-path depth, known gaps, and
occasional fixture drift; they do not replace automated coverage.
