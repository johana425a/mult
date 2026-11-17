# DeepSteam project log

This is the dated record of program, packaging and publication changes. Every
program change or package rebuild must append a section here before it is
published. Times are local (Asia/Shanghai). Keep user data, credentials and
machine-specific paths out of this file.

## 2026-10-28 — Reading materials and collections can be deleted in archived workspaces

- Symptom: the account-wide reading library still listed materials and
  collections from archived workspaces, but deleting them returned HTTP 404
  `Restore this workspace before changing its data.`
- Cause: `_install_request_workspace` rejected every non-GET request against an
  archived workspace, including explicit library cleanup deletes.
- Change: allow `DELETE /api/reading/...` against an archived workspace. Other
  writes (create, upload, activate, position) remain blocked.
- Files: `upstream/DeepTutor/deeptutor/api/routers/auth.py`.
- Verification: a disposable archived workspace deleted a material (HTTP 200,
  `removed_from` returned) and a collection (HTTP 200); the real `111`/`222`
  data was unchanged. Installer self-test and full payload CRC passed.
- Package: installer payload and manifest synced; see the package sections
  below.

## 2026-10-28 — Books can be deleted in archived workspaces

- Symptom: a book in an archived workspace could not be deleted from the
  account-wide book library.
- Cause: the same archived-workspace request guard; book deletion uses
  `DELETE /api/books/{book_id}`.
- Change: extend the cleanup exception to `/api/books/`.
- Files: `upstream/DeepTutor/deeptutor/api/routers/auth.py`.
- Verification: a disposable archived workspace deleted
  `bk_f0896f1b74` (HTTP 200, `deleted=true`); the real `111` book remained.
- Package: installer payload and manifest synced.

## 2026-10-30 — A successful review closes stale failure records

- Symptom: `recent failure` / `近期失败` stayed visible after a later review of
  the same objective was answered correctly.
- Cause: `record_quiz_attempt` only graduated an error record when the exact
  same `question_id` was answered correctly. Review generates new question IDs,
  so old active records remained forever and kept `recent_failure`, the +20
  risk and error priority alive.
- Change: an independent correct review of the same knowledge point graduates
  every older `active`/`retrying` error record for that objective. A later
  qualitative pass does the same. Same-question retries keep their existing
  retry history. Hinted answers and non-review answers do not clear unrelated
  errors.
- Files: `upstream/DeepTutor/deeptutor/learning/service.py`.
- Verification: on a copy of the real biochemistry state, a new independent
  correct review changed `active` errors `2 → 0`; non-review and hinted reviews
  left both records active; other objectives were unchanged. Current learning
  data was not modified.
- Package: installer `4 051 248 071` bytes, SHA256
  `962915fd6265d6642b3aaef7436e21a43e014242304e9735b28bcec8caea8955`;
  outer ZIP `DeepSteam-r11.6.8-settings-x64.zip`.

## 2026-10-30 — Installer and package sync for r11.6.8

- Installer payload entries replaced for the two `auth.py` copies and the two
  `learning/service.py` copies; `installer/payload-manifest.json` and the
  installed copy were regenerated.
- Installer self-test: PASS, 184913 files.
- Full payload CRC: 184913/184913 passed.
- Installed-file manifest: 184911/184911 passed before the latest service
  change; the changed service files were then checked against the new manifest.
- Package files: `PACKAGE-STATUS.json` records `repair_3`, `repair_4` and
  `repair_5`; `SHA256SUMS.txt` was regenerated.
- Outer ZIP was rebuilt as `DeepSteam-r11.6.8-settings-x64.zip` and its inner
  installer hash was verified.

## 2026-10-30 — Public source publication r11.6.8

- The public working tree is updated to the `2026.10.19-r11.6-settings`
  source snapshot (package r11.6.8), preserving Git history.
- The snapshot adds 98 files and modifies 133 files relative to the previous
  public tree; no files are removed.
- The three changes above are applied to the snapshot, and this log is added at
  the repository root.
- Release tag: `r11.6.8-settings`.
- Release assets: the 4 GB installer is split into parts smaller than GitHub's
  2 GB per-asset limit, with a join script and checksums; the source ZIP and
  package metadata are attached separately.
- Status: publication commit and release upload are recorded in the next entry
  once they complete.

## 2026-10-31 — Public source and release published

- Source commit `af33394c8c3d504e38e71d6526ff20046b7fb064` pushed to
  `johana425a/mult` `main`.
- Public source manifest re-verified: 11973 files, 0 failures.
- GitHub Release `r11.6.8-settings` published:
  `https://github.com/johana425a/mult/releases/tag/r11.6.8-settings`.
- Release assets verified by GitHub's SHA256 digests:
  - `DeepSteam-Setup-2026.10.19-r11.6-settings-x64.exe.part001`
  - `DeepSteam-Setup-2026.10.19-r11.6-settings-x64.exe.part002`
  - `DeepSteam-Setup-2026.10.19-r11.6-settings-x64.exe.part003`
  - `JOIN-INSTALLER.cmd`
  - `DeepSteam-Source-r11.6-settings.zip`
  - `PACKAGE-STATUS.json`, `SHA256SUMS.txt`, `RELEASE-ASSETS.txt`,
    `RELEASE-NOTES.md` and this log.
- Joined installer SHA256:
  `962915fd6265d6642b3aaef7436e21a43e014242304e9735b28bcec8caea8955`.
- The three-part upload was performed over the direct GitHub route after the
  local proxy proved slower; all three parts report `state=uploaded` and the
  expected sizes.

## 2026-11-01 — Empty mastery-grade replies now get visible text

- Symptom: some mastery turns showed an empty “completed” block after the
  learner answered. The question card and grading were correct, but no
  assistant text appeared.
- Diagnosis: the Harness task completed with `result: ""`. The raw assistant
  message contained only a `reasoning` block (1123 chars) and no `text` block;
  `stopReason` was `stop`. The adapter correctly persisted an empty final
  answer. In the current review session, 3 of 6 `mastery_grade` turns were
  empty; `mastery_quiz` turns can intentionally carry no text because the
  question is rendered on its own card.
- Change: `integration/harness_turn.py` now keeps the structured
  `mastery_grade` payload. If the model finishes a graded turn with no visible
  text, it emits a short deterministic fallback: whether the answer was
  correct, whether the objective was mastered, and the next objective when
  available. No extra model call and no repeated grading.
- Files: `integration/harness_turn.py`,
  `tests/r11/test_harness_turn_fallback.py`.
- Verification: 5 focused tests pass; the fallback uses the real grade payload
  from the affected turn. The installed DeepSteam runtime was restarted with
  the patch.
- Scope: this fixes blank `mastery_grade` replies. Empty `mastery_quiz` turns
  remain valid card-only turns and may still render as blank completed blocks
  until the frontend hides them.
- Publication status: the source change is committed locally; GitHub push and
  installer/Release re-upload are pending because the GitHub OAuth grant was
  revoked during the security cleanup.

## 2026-11-01 — Completed answers no longer lose their final tail

- Symptom: an answer stopped mid-sentence (for example at “② 把 T→R 的分子
  链接”), even though the turn was marked completed and the rest of the
  question existed in the stored task result.
- Diagnosis: the Harness task result contained the complete 4406-character
  answer, but the streamed assistant content contained only 4261 characters.
  The final `assistant/message` arrived while the task settled, so
  `task.result` had the tail but the UI stream never received its last
  145-character delta. This is a completion/polling race, not model
  truncation and not a database limit.
- Change: track the last visible stream and, after a completed task, emit only
  the suffix that exists in `task.result` but not in the streamed text. The
  helper refuses to guess when the prefix differs, so it cannot duplicate or
  replace already rendered content.
- Files: `integration/harness_turn.py`,
  `tests/r11/test_harness_turn_fallback.py`.
- Verification: 8 focused tests pass, including the real 4406/4261 case where
  the helper returns exactly the missing 145-character tail. The installed
  DeepSteam runtime was restarted with the patch.
- Scope: fixes tails missing from streamed chat messages. It does not change
  how final answers are generated.
- Publication status: local source commit only; GitHub push and
  installer/Release re-upload are pending.

## 2026-11-01 — Local installer package rebuilt with the chat fixes

- Replaced `integration/harness_turn.py` in the single-file installer payload and
  regenerated `installer/payload-manifest.json`.
- Installer self-test: PASS, 184913 files.
- Full payload CRC: 184913/184913 passed.
- Entry policy gate: PASS.
- New installer: `4 060 991 339` bytes, SHA256
  `1c70427dd80300c83c7e5e70d9bb09527223f02ba72b7fe1faa6e3737ab5c27f`,
  payload `d0908a33…`.
- New outer ZIP: `DeepSteam-r11.6.8-settings-x64.zip`, `4 099 707 963`
  bytes, SHA256
  `ca85531c493394741bdafce084d53d839f16a1abe78498b8222cb9b0b67934ed`.
- `PACKAGE-STATUS.json` records `repair_6`; `SHA256SUMS.txt` regenerated.
- The published GitHub Release still carries the previous installer assets;
  re-upload is pending until GitHub authorization is restored.

## 2026-11-02 — Mastery tutor discovers workspace materials when none are selected

- Symptom: a biochemistry mastery path taught from general knowledge while the
  workspace contained 38 files, including `338生物化学考纲.md` and textbook
  chapters. The learner expected the tutor to read those materials.
- Diagnosis: the path's `mastery_topic_sources` had one `goal` row and **zero
  file sources**; `source_index` and the `[Topic Materials]` manifest were
  empty. The workspace tools (`workspace_list`, `workspace_search`,
  `workspace_read`, `workspace_document_read`) were mounted, but the mastery
  playbook only described explicitly selected topic materials and never told
  the tutor to search the workspace when the manifest was empty. The UI copy
  promising automatic discovery was therefore ahead of the prompt behavior.
- Change: add a mastery playbook rule in both languages:
  - When `[Topic Materials]` is absent/empty, call `workspace_list` /
    `workspace_search` for the current objective;
  - read relevant files with `workspace_document_read` or `workspace_read`;
  - name what was read and ground the lesson in it;
  - if nothing relevant exists, say so and only then fall back to general
    knowledge;
  - never ask the learner to upload a file already in the workspace.
- Files: `runtime/deeptutor-packages/.../mastery/prompts/{en,zh}/mastery_loop.yaml`,
  the matching site-packages copies,
  `tests/r11/test_mastery_workspace_discovery_prompt.py`.
- Verification: prompt regression test passes for both en/zh; installer
  self-test PASS (184913 files); full payload CRC 184913/184913; entry policy
  PASS.
- New installer: `4 070 761 304` bytes, SHA256
  `0b41d33ce0096bbc3879e5190964995986360b7e8c7afee35bdd7bea93125cff`,
  payload `7290adce…`.
- New outer ZIP: `4 109 478 747` bytes, SHA256
  `a55b05cccc546ed2435897e33efacfcd4085b750bba7ed13845ba29e584e5966`.
- `PACKAGE-STATUS.json` records `repair_7`; `SHA256SUMS.txt` regenerated.
- The installed app was restarted with the new playbook. GitHub publication
  and Release asset replacement remain pending.

## 2026-11-02 — Review sessions are reused; empty drafts are hidden

- Symptom: one mastery topic showed 8 conversations, four of them
  near-identical “我们来复习一下我已经学过的内容…” threads, plus a
  one-message “New conversation” draft.
- Diagnosis: `startReview` set the opening prompt and navigated to
  `masterySessionRoute(pathId, "review")`, a route with no session id.
  `useMasteryStudySession` therefore called `newSession(...)` on every click.
  The sessions list shows every conversation bound to the path, including
  abandoned drafts, and titles are derived from the identical opening line.
- Change:
  - Frontend `startReview` now reuses the most recent non-archived review
    session (`mastery_session_mode === "review"`, `message_count > 0`) and only
    creates a new review conversation when none exists.
  - `topic_sessions` now exposes `mastery_session_mode` and hides one-message
    `New conversation` / `新对话` drafts when they have no pending question and
    no active turn. The draft still exists; it is only omitted from history.
  - `TopicSession` typing includes `mastery_session_mode`.
- Files: mastery `page.tsx`, `lib/learning-api.ts`,
  `deeptutor/learning/navigation.py` (both runtime copies and source).
- Frontend build: Next 16.2.3, build id `f1LvkMtQlu4ltJ2YYn4HB`,
  1433 non-node_modules files, 515 replaced / 3 removed; `server.js` is 8016
  bytes with the reviewed image-cache policy present.
- Verification: frontend typecheck/build passed (47 static pages); all 1433
  built files match the regenerated payload manifest; installer self-test PASS
  (184913 files); full payload CRC 184913/184913; entry policy PASS; backend
  HTTP 200 and frontend HTTP 307 after restart.
- New installer: `4 081 581 585` bytes, SHA256
  `afa791e8955e0474a5d1a6ece531e15c8bd62885c0590df9df35b7306d63919d`,
  payload `7ecce364…`.
- New outer ZIP: `4 120 299 705` bytes, SHA256
  `a689b0b9e0daf07b09cb15575fb7f5cbd2d912b2df5ff99a24eb188e64973c51`.
- `PACKAGE-STATUS.json` records `repair_8`; `SHA256SUMS.txt` regenerated.
- GitHub publication and Release asset replacement remain pending.

### Final packaging correction

- The first `repair_8` package still had the old 13512-byte `navigation.py`
  inside the installer even though the installed runtime was new. `repair_9`
  replaces both packaged copies with the 14317-byte version and regenerates the
  manifest.
- Final installer: `4 091 322 776` bytes, SHA256
  `e2619fafe73c77b9ea172fc206f4118ff3a2f7379bc77e6c8343a8ab4de56304`,
  payload `1f89f145…`.
- Final outer ZIP: `4 130 041 353` bytes, SHA256
  `da29693edc28539189efe6bc1312351a840d7ab010d82d6c1270566c60f9b866`.
- Final checks: installer self-test PASS (184913 files), payload CRC
  184913/184913, entry policy PASS; both packaged `navigation.py` rows and all
  1433 frontend files match the extracted manifest.
- `PACKAGE-STATUS.json` records `repair_9`; `SHA256SUMS.txt` regenerated.

## 2026-11-03 — Card-answer turns no longer persist an empty assistant message

- Symptom: after answering a mastery question card, the UI showed only the
  raw “Mastery Grade” tool result (and sometimes the next quiz card) with no
  assistant sentence. Several completed turns had `messages.content = ''`
  (observed ids 228, 234, 238, 240, 248).
- Diagnosis: a card answer is graded by the executor **before** the tutor's
  first token (`_grade_submitted_card_answer`). That ruling is emitted as a
  `mastery_grade` tool result and stored in
  `context.metadata['mastery_card_grade']`, but it never passes through
  `_dispatch_tool_calls`. The empty-final fallback therefore had no
  `last_mastery_grade` to read; the final `content` event was empty and the
  turn persisted as blank.
- Change: seed `entry['last_mastery_grade']` from
  `context.metadata['mastery_card_grade']` when the turn opens with a
  pre-graded card answer, accepting either the direct payload or a nested
  `{'mastery_grade': payload}`. The existing fallback then writes a short
  visible sentence instead of leaving only the tool result.
- Files: `integration/harness_turn.py`; packaged installer entry plus manifest.
- Verification: the real turn `turn_1793712455790_a03b55e712` grade payload
  produces a 43-character visible sentence. Installer self-test PASS
  (184913 files); payload CRC 184913/184913; entry policy PASS; installed
  manifest entry matches.
- New installer: `4 101 066 254` bytes, SHA256
  `872f104bd0f39eaeb3a3d18354709af42893784f2538104c1dc4efaabfc03f48`,
  payload `58f4def5…`.
- New outer ZIP: `4 139 785 404` bytes, SHA256
  `b62e1c00ab42314ffdb1157b048cac990aad88c181a835e3d1d94af7ee7dea27`.
- `PACKAGE-STATUS.json` records `repair_10`; `SHA256SUMS.txt` regenerated.
- Existing blank historical messages are not rewritten. The fix applies to
  subsequent card-answer turns; a one-time backfill can be added separately.
- GitHub publication and Release asset replacement remain pending.

## 2026-11-03 — Repository ignore rules hardened

- Added three patterns to `.gitignore`: `*.db`, `**/.deeptutor/`, and
  `*.log`. These close the remaining gaps around standalone SQLite databases,
  mastery runtime state, and stray log files.
- Re-ran the tracked-file audit after the change: 11,978 tracked files, zero
  matches for root `runtime/`, `data/`, `logs/`, `cache/`, `.env`,
  `node_modules`, `.next`, `.dsh`, `harness-state`, SQLite/DB files,
  `credentials.json`/`auth.json`/`deepsteam-storage.json`, cookies,
  `control-token`, `.pyc`, `.pfx`, `.p12`, `.deeptutor`, or `*.log`.
- The new rules were verified with `git check-ignore` for root and nested
  `*.db`, `*.log`, and `.deeptutor/` paths.
- No tracked file was removed or rewritten; this is prevention only.

## 2026-11-05 — Read-then-silent turns get one visible continuation

- Symptom: the microbiology tutor answered “你问的是「微生物的五大共性及其推论」。
  这道题我先读准教材原文，再讲解。第六章之前的内容在第四章开头。” and then
  stopped, even though it had successfully read the textbook.
- Diagnosis: the turn called `read` on
  `周德庆《微生物学教程》（第4版）.md` (lines 577–661, 5973 chars). The next
  assistant message contained only reasoning (4971 chars), no text and no tool
  call; the task completed with the 50-character lead-in as its result. Because
  the result was not empty, the empty-final fallback did not fire. This is the
  same reasoning-only final-message failure seen in blank grade turns, but now
  hidden behind a non-empty preamble.
- Change: track the last tool result and whether an assistant message after it
  produced visible text. If a read-like tool (`read`, `grep`, `glob`,
  `workspace_read/search/list`, `workspace_document_read/prepare`) is followed
  by no text or a reasoning-only message, run one continuation asking for the
  full answer. Reset the watchdog state for that retry. If the retry also fails,
  append an explicit interruption note instead of leaving the lead-in alone.
- Files: `integration/harness_turn.py`,
  `tests/r11/test_harness_turn_fallback.py`.
- Verification: 13/13 focused tests pass, including read+empty, read+no message,
  read+text, terminal quiz, and localized continuation prompts. Installer
  self-test PASS (184913 files); payload CRC 184913/184913; entry policy PASS;
  installed manifest entry matches.
- New installer: `4 110 810 761` bytes, SHA256
  `35307872460a0b7c65212e068465a9dbdbbcc73fbe51f0c9354ec2a662372633`,
  payload `11b8ff06…`.
- New outer ZIP: `4 149 530 672` bytes, SHA256
  `b0229579e92075556a468209d6a6bcaef0fc42458437c8bbd86d90e7523a6b3c`.
- `PACKAGE-STATUS.json` records `repair_11`; `SHA256SUMS.txt` regenerated.
- Limitations: one continuation attempt; the synthetic follow-up prompt exists
  in the Harness session but is not shown as a DeepTutor user message. Existing
  already-truncated history is not rewritten.
- GitHub publication and Release asset replacement remain pending.

## 2026-11-06 — Empty answer turns get one continuation

- Symptom: a 214-character mastery answer received an assistant message with
  **zero content** and a completed turn, with no tool card and no visible
  response at all.
- Diagnosis: `turn_1793956528686_2f29811cf5` / message `272` contained only
  session/progress/empty-content/result/done events. There was no
  `mastery_grade` payload and no read-like tool, so both the grade fallback and
  the read watchdog were inapplicable. The model returned an empty final
  response.
- Change: after a completed task with an empty result, no grade payload and no
  terminal override, run one continuation asking for a visible answer (and for
  grading first when the learner's message is an answer). If the retry also
  produces nothing, append an explicit “no visible answer” note instead of
  persisting a blank assistant message.
- Files: `integration/harness_turn.py`,
  `tests/r11/test_harness_turn_fallback.py`.
- Verification: 14/14 focused tests pass (including localized empty-final
  prompt/note); installer self-test PASS (184913 files); payload CRC
  184913/184913; entry policy PASS; installed manifest entry matches.
- New installer: `4 120 555 598` bytes, SHA256
  `307ec069a1284dd451c86cc95f399ca32030b0328fb79e630e97156bf529321f`,
  payload `e5546175…`.
- New outer ZIP: `4 159 276 034` bytes, SHA256
  `c62ad7ca30271bbb6e27bd2e764e19113a5dba9e79ed33a1398bbebabc3e1025`.
- `PACKAGE-STATUS.json` records `repair_12`; `SHA256SUMS.txt` regenerated.
- Limitations: one continuation attempt; existing blank message `272` is not
  rewritten. The synthetic follow-up lives in the Harness session, not the
  DeepTutor transcript.
- GitHub publication and Release asset replacement remain pending.

## 2026-11-06 — Open questions keep their own card label

- Symptom: a review that announced “烈性噬菌体的繁殖五步与一步生长曲线” showed
  a card titled with that lesson but containing the previous “六大营养要素及
  其功能” question. The learner had never answered that older question.
- Diagnosis: the nutrition question
  `588f43de106b4d52adc5e99ca67cdb40` was still `awaiting_input`. The new
  `mastery_quiz` call requested phage `m2_kp1`, but `register_question`
  returned the existing `m3_kp0` interaction (`status: already_pending`) and
  ignored the new parameters. `build_question_card` then used the **new**
  request's `kp.name` for the title while the body came from the **old**
  pending question, producing the mismatch. The model also announced the new
  lesson instead of surfacing the unanswered card.
- Change:
  - Build the card title from the pending question's own knowledge point when
    the engine re-presents an open question.
  - The `already_pending` result now names that objective and explicitly says
    not to claim a new lesson.
  - The mastery playbook now requires checking
    `mastery_status.pending_interaction` before announcing a new objective or
    calling `mastery_quiz`; answer or skip the open question first.
- Files: `capabilities/mastery/tools.py`,
  `capabilities/mastery/prompts/{en,zh}/mastery_loop.yaml` (both runtime
  copies and source).
- Verification: Python compile PASS; prompt YAML parse PASS; installer
  self-test PASS (184913 files); payload CRC 184913/184913; entry policy PASS;
  installed manifest entries match.
- New installer: `4 130 392 428` bytes, SHA256
  `66254946ce2b9cfbdb70715d5c97faf898202b4e744a2f05433f7f12ecce4114`,
  payload `f79f0acd…`.
- New outer ZIP: `4 169 113 632` bytes, SHA256
  `65b9710367bfa2d45693b9143dbab4f17b423c2c9fc1ffa0171d173d7b4f6fa2`.
- `PACKAGE-STATUS.json` records `repair_13`; `SHA256SUMS.txt` regenerated.
- The existing nutrition question remains open by design until answered or
  skipped; the fix makes the next presentation correctly labelled and
  instructs the tutor not to claim a different lesson.
- GitHub publication and Release asset replacement remain pending.

## 2026-11-14 — Context compaction stays out of the transcript

- Symptom: after a mastery quiz card, the chat displayed a 5984-character
  internal checkpoint (“Primary Request and Intent”, “Key Technical Concepts”,
  “Files and Code”, “Next Step”, …) as if it were the tutor's answer.
- Diagnosis: Harness auto-compacted the long session and emitted
  `compaction/start`, `compaction/summary` and `compaction/end`
  (`compactionId 6cad43ec…`, turn 37). The adapter streamed the summary text as
  normal assistant content and persisted it as message `454`; the task's final
  result was empty.
- Change: `integration/harness_turn.py` now marks compaction events, drops
  summary-shaped text in `emit_text`, clears a summary final result, and
  suppresses the empty-answer note for a compaction-only turn. Compaction
  remains available to Harness internally.
- Files: `integration/harness_turn.py`,
  `tests/r11/test_harness_turn_fallback.py`.
- Verification: 16/16 focused tests pass, including compaction-summary
  detection and normal teaching text; installer self-test PASS (184913 files);
  payload CRC 184913/184913; entry policy PASS; installed manifest entry
  matches.
- New installer: `4 140 137 703` bytes, SHA256
  `b636f13de80cf58e703685e53c3bd6b08a533619264ee000c1cf9649502359ad`,
  payload `642c5c1e…`.
- New outer ZIP: `4 178 859 521` bytes, SHA256
  `9aad3b81eed42a48dbd7dcf2967f9c05b5c6dd59e0a4314afe3c704d2b63fea6`.
- `PACKAGE-STATUS.json` records `repair_14`; `SHA256SUMS.txt` regenerated.
- The already-persisted summary message `454` is not rewritten; subsequent
  compaction turns stay silent.
- GitHub publication and Release asset replacement remain pending.

## 2026-11-14 — Mastery planning stays out of visible text

- Symptom: before a mastery quiz, the tutor wrote its own planning as the
  visible answer: `due_reviews 3. Next: m1_kp5 ... Ask a discriminating card`,
  `Good item: ...`, `Ask: ... Correct A.`, `Pose.`.
- Diagnosis: this was not hidden reasoning. Harness turn 48 / message `476`
  contained a **text block** with 354 characters of planning, followed by the
  `mastery_quiz` call. The model put its scratchpad in the visible channel.
- Change:
  - Add a mastery-only planning sanitizer in `integration/harness_turn.py`.
  - Match fixed line-start markers: `due_reviews`, `Next: m...`,
    `Ask a discriminating card`, `Good item:`, `Ask: ... Correct`, `Pose.`,
    `Mastery ... need ...`, `One more`.
  - Buffer by line so planning does not flash before removal.
  - `Pose.` strips only the label and keeps trailing teaching; the other
    markers remove the planning line.
  - If only planning remains: with a quiz card show `先复习这一项。`; without a
    card show `我们继续。`.
  - Add the visible-text rule to the mastery playbook and the `mastery_quiz`
    tool description.
- Files: `integration/harness_turn.py`,
  `tests/r11/test_harness_turn_fallback.py`,
  `capabilities/mastery/tools.py`,
  `capabilities/mastery/prompts/{en,zh}/mastery_loop.yaml` (runtime copies and
  source).
- Verification: 21/21 focused tests pass; Python compile PASS; prompt YAML
  parse PASS; installer self-test PASS (184913 files); payload CRC
  184913/184913; entry policy PASS; installed manifest entries match.
- New installer: `4 149 991 066` bytes, SHA256
  `6db506eee459d0a4f858d95918c41ef9174f0ef702c01ab0b73c18e9c3494333`,
  payload `530a6c2e…`.
- New outer ZIP: `4 188 713 689` bytes, SHA256
  `cb2c213080eeff06c17c6d5a96a9da65ff5eaea4a41b278249662af92382ae30`.
- `PACKAGE-STATUS.json` records `repair_15`; `SHA256SUMS.txt` regenerated.
- The marker table is intentionally narrow; a new phrasing can still leak.
  Existing message `476` is not rewritten.
- GitHub publication and Release asset replacement remain pending.

## 2026-11-14 — Echoed compaction summaries keep their teaching

- Symptom: a 4098-character reply began with the full `Primary Request and
  Intent` checkpoint and then continued into real DNA teaching. This was the
  second compaction-summary appearance after `repair_14`.
- Diagnosis: Harness injected the compaction summary as a **user message**
  (session rows `compaction/start`, `compaction/summary`, `user/message`,
  `compaction/end`). The model echoed that summary at the front of its visible
  text and then taught. The per-chunk detector saw only a 30-character
  `## Primary Request and Intent` fragment, not enough markers to classify it.
- Change:
  - Capture the summary text from `compaction/summary`.
  - Strip that exact summary from the front of assistant text, including
    cumulative stream chunks.
  - Hold the stream while it is only a partial summary prefix; preserve the
    teaching remainder.
  - Apply the same strip to the final task result.
- Files: `integration/harness_turn.py`,
  `tests/r11/test_harness_turn_fallback.py`.
- Verification: 24/24 focused tests pass, including echoed summary, partial
  prefix, normal text, planning markers, compaction fallback. Installer
  self-test PASS (184913 files); payload CRC 184913/184913; entry policy PASS;
  installed manifest entry matches.
- New installer: `4 159 737 995` bytes, SHA256
  `adbec2ecfd72601acb7347a13c920783412c83bba5ff922b459ce6c6dcfc5def`,
  payload `4af0bb5c…`.
- New outer ZIP: `4 198 461 212` bytes, SHA256
  `f2b4a02e83de967a0c9b92f1f66e6405ccb470f61d3cf65d00f912b5c16295b8`.
- `PACKAGE-STATUS.json` records `repair_16`; `SHA256SUMS.txt` regenerated.
- Exact-prefix stripping assumes the model echoes the injected summary; a
  paraphrase falls back to the earlier heading filter. Existing message `550`
  is not rewritten.
- GitHub publication and Release asset replacement remain pending.

## 2026-11-14 — DeepSteam r11.6.9 versioning and branding

- Release line: `2026.11.14-r11.6.9-settings`; GitHub tag will be
  `r11.6.9-settings` when publication resumes.
- Added `scripts/release_version.py`:
  - `RELEASE-IDENTITY.json` is canonical;
  - `--set` syncs `LOCAL-BUILD-INFO.json`, `PACKAGE-STATUS.json`,
    `DISTRIBUTION-INFO.json` and the installed copies;
  - `--check` fails on any mismatch; `--next` computes the next patch.
- Branding:
  - user-facing locale values rebranded from DeepTutor to DeepSteam;
  - About page now shows `DeepSteam version` and `DeepSteam engine version`
    separately;
  - added `GET /api/app/version` returning
    `{"deepsteam_version":"2026.11.14-r11.6.9-settings","engine_version":"1.6.14"}`;
  - README/RELEASE product references rebranded, while upstream hrefs,
    LICENSE, copyright and source provenance are preserved.
- Build: Next 16.2.3, 47 static pages; frontend payload 1433 files,
  518 replaced / 6 removed; image-cache policy present.
- Verification: version script PASS (6 files); self-test PASS (184913 files);
  payload CRC 184913/184913; entry policy PASS; `/api/app/version` returns the
  expected pair.
- New installer: `4 200 299 946` bytes, SHA256
  `4d28a29ec85a48ebc923d3bd5d035d18cea52c63d0eb2b80f45461a970686023`,
  payload `2cc723e4…`.
- New outer ZIP: `4 239 023 916` bytes, SHA256
  `1fb25b9169c9b546dd855898d678685147317114c003388d5476a68843fb29af`.
- `PACKAGE-STATUS.json` records `repair_17`; previous installer retained at
  `previous/DeepSteam-Setup-2026.10.19-r11.6-settings-x64.exe`.
- Limitation: the compiled C# installer wrapper still prints the old
  `2026.10.19` label in its self-test banner; payload manifest, filename,
  package status and runtime About endpoint are r11.6.9.
- GitHub publication and Release asset replacement remain pending.

## 2026-11-17 — Mastery quiz lead-in is card-owned (r11.6.10)

- Symptom: a quiz turn still exposed planning prose before the card and a
  lead-in after it. The wording (`The learner got ... Next: due_reviews`, `Now
  pose`, `Good choice`, `Let me review`, `Options ... Correct A`, `Lead-in one
  line`) did not match the fixed marker table, so the sanitizer missed it.
- Change:
  - `mastery_quiz` accepts an optional `lead_in`: at most 500 characters,
    inline prose only; invalid values reject the call and ask the model to fix it.
  - `lead_in` is stored on `PendingQuestion` and the question card; an
    `already_pending` call keeps the original card and lead-in.
  - New cards carry `lead_in_version: 1`; missing lead-in falls back to
    `先复习这一项。` / “Let's review this one.”, while old cards stay silent.
  - Entire mastery turns buffer assistant text. If a quiz card is posted, the
    buffer is discarded; the card alone carries `lead_in`. If the quiz call
    fails, the buffer and the error are shown.
  - The playbook and tool description require teaching and quizzing to be
    separate turns, with no free prose in a quiz turn.
- Files: `integration/harness_turn.py`, `capabilities/mastery/tools.py`,
  `learning/models.py`, `learning/question_card.py`,
  `components/chat/home/MasteryQuestionCard.tsx`,
  `lib/mastery-question.ts`, prompt copies and `tests/r11/test_mastery_lead_in.py`.
- Verification: lead-in validation tests 3/3; version script PASS (6 files);
  frontend build PASS (47 pages); installer self-test PASS (184913 files);
  payload CRC 184913/184913; entry policy PASS; About endpoint returns
  `{"deepsteam_version":"2026.11.17-r11.6.10-settings","engine_version":"1.6.14"}`.
- New installer: `4 221 063 084` bytes, SHA256
  `0c36b0b57d7df09362f838aa6cf1e29952e44f383b45980dc3e890d29ef5a0b3`,
  payload `178b4922…`.
- New outer ZIP: `4 259 787 650` bytes, SHA256
  `2dde2bf6efd1023706d0a320328747036a302af7641f78cbd9d7768cab4e8914`.
- `PACKAGE-STATUS.json` records `repair_18`; previous r11.6.9 installer is in
  `previous/`.
- Limitation: whole-turn buffering delays mastery teaching text to turn end;
  old cards without `lead_in_version` remain silent; the compiled wrapper
  self-test banner still uses the legacy label.
- GitHub publication and Release asset replacement remain pending.















## 2026-11-17 — Workspace source grounding before mastery teaching (r11.6.11)

- Symptom: the tutor taught chapter 12 physical chemistry from memory, then admitted
  after the learner challenged it that it had not opened the chapter. The path had
  no selected materials and the mastery loop left reading to the model.
- Change:
  - Before every mastery turn, retrieve the current objective from the workspace:
    Markdown/TXT plus PDF/Office/EPUB/HTML through the shared document extractor.
  - Split by headings or bounded chunks; rank by objective/module terms and file
    names; inject up to 8 located excerpts (about 10k chars) as a
    `[Workspace Source]` system block.
  - Cache parsed chunks by file path + mtime + size; never reload unchanged files.
  - The adapter appends one source footer at the end; no inline citations. Missing
    matches are labelled as general knowledge; unreadable files are named.
  - The prompt treats source text as OCR: correct obvious typos, flag uncertain
    numbers/formulas/terms, and never write a source block itself.
- Files: `integration/harness_turn.py`, `learning/source_grounding.py`,
  mastery prompts, `tests/r11/test_lead_in...` (existing suite).
- Verification: source query for chapter 12 returned 8 located excerpts; version
  check PASS; installer self-test PASS (184913 files); CRC 184913/184913; policy PASS;
  About endpoint returns r11.6.11.
- New installer: `4 230 856 590` bytes, SHA256
  `e81f5c7f9ecae3cc63bd036dbb07c7baf589a4ca8d716eded8d1cfbf76954471`.
- New outer ZIP: `4 269 581 826` bytes, SHA256
  `db0e084a8d0d01a6318747fd3a811915ba690455b6615535c16480e180eb02db`.
- `PACKAGE-STATUS.json` records `repair_19`; previous r11.6.10 installer is in
  `previous/`.
- Limitation: keyword retrieval, not embeddings; first parse of huge PDFs can be slow;
  the compiled wrapper self-test banner still prints the legacy label.
- GitHub publication and Release asset replacement remain pending.

## 2026-11-17 — Structured teaching restores the automatic quiz cadence (r11.6.12)

- Symptom: after r11.6.10, a quiz turn discarded all free prose, so the previous
  "teach then automatically quiz" flow became "teach-only, wait for the learner to
  ask for a question" or "card-only".
- Change:
  - mastery_quiz accepts optional 	eaching_text (Markdown, <=20,000 chars).
  - Card order is `teaching_text -> source footer -> lead_in -> card`.
  - 	eaching_text containing planning markers is rejected; free assistant prose
    is still discarded on quiz turns, so planning cannot leak.
  - The adapter injects the retrieved source footer into the card metadata.
  - Playbook and tool description require the structured teaching + lead_in call.
  - Old cards without 	eaching_text remain unchanged.
- Files: `integration/harness_turn.py`, mastery tools/loop/models/question_card,
  frontend card/parser, prompts, tests.
- Verification: teaching_text validation PASS; frontend build PASS (47 pages);
  installer self-test PASS (184913 files); CRC 184913/184913; policy PASS; About
  endpoint returns r11.6.12.
- New installer: `4 251 646 617` bytes, SHA256
  `cd5263e0ebf0d79828fae277bf04714d869d08c1371e1aaef5231b157978cd4b`.
- New outer ZIP: `4 290 372 342` bytes, SHA256
  `8042457ea51a108901855f9a86c2c2f2e4c52244b0f06d3420cadf6a637ed36c`.
- `PACKAGE-STATUS.json` records `repair_20`; previous r11.6.11 installer is
  in `previous/`.
- Limitation: a model that omits teaching_text still produces a card-only turn;
  old cards have no teaching body; compiled wrapper self-test banner retains the
  legacy label.
- GitHub publication and Release asset replacement remain pending.

## 2026-11-17 — Teaching body leaves the quiz card frame (r11.6.13)

- Symptom: r11.6.12 rendered `teaching_text` inside the mastery card container, so
  the card's left rule and indent wrapped the whole lesson.
- Change:
  - Render `teaching_text` as normal full-width assistant prose above the card.
  - Keep `source_footer` with the teaching body, outside the card.
  - Leave `lead_in`, objective title, prompt, options and answer box unchanged.
  - Render no empty wrapper when `teaching_text` is absent; old cards stay card-only.
  - Normal paragraph spacing between the lesson and the card.
- Verification: frontend build PASS (47 pages); version script PASS;
  installer self-test PASS (184913 files); CRC 184913/184913; policy PASS;
  About endpoint returns r11.6.13.
- New installer: `4 271 930 371` bytes, SHA256
  `465fdd3b250c94f8edc422ce3495e1bcc0556da569c4d5ebcd3ff9b866476e83`.
- New outer ZIP: `4 310 656 477` bytes, SHA256
  `2bc9dfcf8a5b70da7dfc0f6ed527afe1db310a2175bcddb480125a9977e31e63`.
- `PACKAGE-STATUS.json` records `repair_21`; previous r11.6.12 installer is in
  `previous/`.
- Limitation: visual confirmation is manual; compiled wrapper self-test banner
  retains the legacy label.
- GitHub publication and Release asset replacement remain pending.

## 2026-11-17 — Source footer follows the lesson, not the scheduled objective (r11.6.14)

- Symptom: a lesson about the glycosidic bond showed enzyme-kinetics chapters as
  its "教材依据", the same footer did not change with the lesson, and the block was
  rendered inline as one line.
- Change:
  - Build the source footer from `teaching_text` itself, not the pre-read current
    objective. Re-scan workspace sources with the lesson's terms, require at least
    two distinct keyword hits plus lesson overlap, cap at eight excerpts/10k chars,
    and otherwise say no matching source was found.
  - If an existing pending card receives a new `teaching_text`, replace its
    teaching/source fields while preserving the question and `lead_in`.
  - Render the footer as a whitespace-preserving multi-line block.
- Verification: a glycosidic lesson returned chapter 9 sugar excerpts instead of
  chapter 7/8 enzyme chapters; frontend build PASS (47 pages); version check PASS;
  installer self-test PASS (184913 files); CRC 184913/184913; policy PASS.
- New installer: `4 292 603 975` bytes, SHA256
  `458af545a8a94d4e1a9770acd1c0c6cb71e48c1e7975b4ff09194b4f63df3225`.
- New outer ZIP: `4 331 330 658` bytes, SHA256
  `c2034090bf5c4f65ee435904d52d4ce23e3c96efab27d20aa9adf146c2c54b23`.
- `PACKAGE-STATUS.json` records `repair_22`; previous r11.6.13 installer is in
  `previous/`.
- Limitation: keyword matching, not embeddings; first scan of large PDFs can be
  slow; historical pending records are updated in memory for display only;
  compiled wrapper self-test banner retains the legacy label.
- GitHub publication and Release asset replacement remain pending.

## 2026-11-17 — OCR term warnings and 4GB installer recovery (r11.6.15)

- Added per-subject glossary storage, known OCR confusions plus edit-distance-1
  near-term detection, and a warning block above mastery cards with
  use-correct/keep/ignore actions and a persistence endpoint.
- Installer recovery: the 4.31GB r11.6.15 image was rejected by Windows even
  after an x64 wrapper rebuild. Rebuilt the payload ZIP from the verified
  r11.6.14 payload, removed source maps, the TypeScript compiler and cytoscape
  demos, updated the manifest rows, and attached it to the 64-bit wrapper.
- Final installer: 3,822,341,755 bytes; entries 161,943; self-test PASS,
  CRC 161,943/161,943, entry policy PASS. About endpoint reports r11.6.15.
- Limitation: compiled wrapper self-test banner still prints its legacy
  version string; visual confirmation remains manual.

## 2026-11-17 — Structured mastery explanation cards (r11.6.16)

- Added mastery_explain with prompt/focus validation, registered it in builtin specs, added MasteryExplainCard and segment handling, and suppressed free assistant prose on every mastery turn.
- Card submit sends the answer as a normal user message; the next turn uses mastery_assess.
- Installer rebuilt at 3,849,426,656 bytes; self-test PASS, CRC 161,943/161,943, policy PASS; About reports r11.6.16.
- Limitation: explanation card source footer is supported by the card but the tool does not yet emit source_footer; self-test banner remains legacy.

## 2026-11-18 - Hide explanation scoring points until submit (r11.6.17)

- MasteryExplainCard hides the focus rubric until the learner submits; afterward it appears as "Scoring points".
- Installer r11.6.17: 3,868,109,954 bytes; 161,943 entries; self-test PASS, CRC 161,943/161,943, policy PASS; About reports r11.6.17.
- Limitation: mastery_explain still does not emit source_footer; the compiled wrapper self-test banner remains legacy.
