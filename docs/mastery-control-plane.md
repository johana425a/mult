# 習熟度学習の制御層

状態：有効
日付：2026-11-25
対象：`mastery_path` の学習、復習、誤答の補習、micro ドリル、言い換え、章末テスト、モジュールのまとめ、次のモジュール。

この文書は、制御層の作業についての唯一の設計上の基準です。習熟度学習の状態、ツール、まとめの画面を変更する前に読んでください。毎回の作業の終わりに、**現在の段階**と**次の作業単位**を更新します。

## 1. 決定事項

```text
Program owns state and transition.
Model owns content only: explain, ask, judge against a rubric.
```

モデルが、モード、カードの種類、ある項目を習得済みとするかどうか、次にどの学習目標に進むかを選ぶことはありません。モデルは、許可された操作が一つだけ記されたスナップショットを受け取ります。

```text
MasteryState
  state_id
  mode
  objective_id
  pending_action
  allowed_actions
  blockers
  summary
```

フロントエンドも同じスナップショットを読み取ります。フロントエンドが独自に `mode + next + pending +
module_summary` を組み合わせてはいけません。

## 2. 状態と担当

| state_id | 意味 | 担当 | 許可される操作 |
| --- | --- | --- | --- |
| `diagnostic` | 新しいコースの最初の最大三問。章を順に回り、違う項目を一問ずつ聞きます。講義の前なので、誤答しても補習はありません（ADR 0029 の 9） | 制御層（`diagnostic_objective`）+ `PendingQuestion` | `quiz` |
| `review_due` | 復習モードでの出題。期限が来た習得済みの項目が先で、なければ長く触れていない項目です。目標点に達していて期限の来た項目もなければ、頼まれるまで出題しません。学習者が一覧で押した項目は、点数や期限に関係なく出します（ADR 0035） | 復習キューに基づく制御層 | `quiz`、`ack_review` |
| `study_explain` | 採点の前に、まだ習得していない概念・設計の内容を教える必要があります | 制御層。カードは explain ツールが投稿します | `explain` |
| `study_quiz` | 選択問題を一問出します。期限の来た習得済みの概念・設計もここで復習します | 制御層 + `PendingQuestion` | `quiz` |
| `wrong_reteach` | 直前の回答が誤答でした。再挑戦の前に教え直します | 制御層。カードは reteach が投稿します | `reteach` |
| `micro_drill` | 誤答した項目のキューを解消しています | 制御層 + micro キュー | `micro_drill` |
| `study_restate` | 学習者が項目を自分の言葉で言い換えます | 制御層。カードは `kind=restate` | `restate` |
| `chapter_test` | 章のすべての項目を習得した後の一問。その章で最も弱い項目を出題します | 制御層（`weakest_objective`）+ `PendingQuestion` | `quiz` |
| `module_summary` | モジュールに合格し、まとめのカードが確認を待っています | 制御層 + `module_summary` | `ack_summary` |
| `next_module` | まとめが確認され、次のモジュールを開始できます | 制御層 | `start_module` |

保存した状態を読み戻すのは `wrong_reteach`、`micro_drill`、`study_restate`、`assess` だけです。ほかの状態は `build_state` が学習の記録から毎回求めます。「次は何か」を示す画面と、出題の対象の確認は `control_plane.next_step` を使います。

現在の状態を決めるのはこの表だけです。既存のフラグ（`review_handoff`、`pending_assess_kind`、`next_kp_required`、`explain_requested`、`quiz_requested`）は、スナップショットに統合されるまでは**派生した入力**であり、独立した担当ではありません。

## 3. 遷移表

| 遷移元 | イベント | 遷移先 | 条件 |
| --- | --- | --- | --- |
| `diagnostic` | 正答、誤答、または飛ばす | `diagnostic`、終わればコースの最初の項目の段階を導出 | 三問に達したか、聞く項目がなくなると終了 |
| `diagnostic` | 学習者が「先に教えて」と書く | コースの最初の項目の段階を導出 | 回答の開始時に `turn_policy` が残りの診断を省く。`teach_first` のコースには診断がない |
| `review_due` | quiz に正答 | 説明が必要な概念・設計は `study_restate`、ほかは `review_due` | 習得済みの判定は ADR 0029 |
| `review_due` | quiz に誤答 | `wrong_reteach` | 誤答を記録済み |
| `study_explain` | explain を投稿 | `assess` | カードの投稿に成功した場合のみ。回答は次のメッセージで届きます |
| `study_quiz` | 正答 | 説明が必要な概念・設計は `study_restate`、ほかは次の項目を導出 | quiz を採点済み |
| `study_quiz` | 誤答 | `wrong_reteach` | 誤答を記録済み |
| `wrong_reteach` | reteach を投稿 | `micro_drill` | カードの投稿に成功した場合のみ |
| `micro_drill` | すべての項目を消化 | `study_quiz` | covered == total。練習として出した項目（`posed`）だけを消化できる |
| `wrong_reteach`、`micro_drill`、`study_restate`、`assess` | 学習者が後回しにするか、別の復習を押すか、「もうできる」を選ぶ | 段階を導出 | `drop_remediation` が残りの訂正と練習を消す（ADR 0035） |
| `study_restate` | restate を投稿 | `assess` | カードの投稿に成功した場合のみ |
| `assess` | 合格 / 不合格 | `mastered` / `study_explain` | 本人の説明があること（ADR 0029） |
| `study_restate` | assess に合格 | `mastered` | 採点基準に合格 |
| `study_restate` | assess に不合格 | `study_explain` | 採点基準に不合格 |
| `chapter_test` | quiz に正答 | `module_summary` | その章の項目についての問題であること |
| `chapter_test` | quiz に誤答 | `wrong_reteach` | 誤答を記録済み |
| `module_summary` | done/review/continue を確認 | `next_module` または `review_due` | 確認を保存済み |
| `module_summary` | 学習者が「続けて」と書く | 次のモジュールの最初の段階を導出 | 回答の開始時に `turn_policy` が行います |
| `module_summary` | 学習者が練習を頼む | 同じモジュールを頼まれた数だけ、最も弱い項目から | 二問以上か変化問題を頼まれたとき、または最後のモジュール。残りは `extra_questions` |
| `review_due` | 学習者が期限の来た復習を飛ばす | 学習モードは学習中の項目、復習モードは次の復習 | その項目は 6 時間、後に回す。期限と習得の記録は変えない（ADR 0035） |
| `review_due`（`ack_review`） | 学習者が練習を頼む | `review_due`（`quiz`）を頼まれた数だけ | 回答の開始時に `turn_policy` が `extra_questions` を保存 |
| `review_due`（`quiz`、頼まれた分） | 学習者が「もう十分」と書く | `review_due`（`ack_review`） | 回答の開始時に `turn_policy` が `extra_questions` を 0 に戻す。開いている追加の問題は飛ばした扱い |
| 大綱以外のすべて | 学習者が「もう十分」とだけ書く | 変わらない | その回答に限り、カードのツールを外す（`LEARNER_STOPS`） |
| `next_module` | モジュールを切り替え | 次のモジュールの最初の段階を導出 | 次のモジュールが存在 |

表にないイベントはすべて不正です。その場合は状態を変えずに、現在の `next_action` を返す必要があります。

## 4. 不変条件

```text
1. A memory objective never requires explain.
2. A concept/design objective never receives mastery from a choice quiz alone.
   A memory/procedure objective needs three counted correct answers in a row (ADR 0029).
3. A wrong answer enters wrong_reteach before another quiz.
4. No card is marked posted before its tool succeeds.
5. Non-next objective cannot receive a card in study.
6. module_summary is visible only in study, and only once per module after ack.
7. Stop, cancel, and failure end in a terminal turn status; never running.
8. A refusal returns {error, next_action}; the model must not guess.
9. Every action that can advance state has exactly one writer.
10. Frontend reads the snapshot; it does not infer a state from several fields.
11. A card refused twice for its wording is posed by the program (ADR 0029, section 8).
12. The lesson is on the card: the desktop app shows no text beside one.
    An answer given with the lesson in view is recorded, not counted (ADR 0029, section 3).
```

## 5. 拒否時の形式

```json
{
  "ok": false,
  "code": "wrong_action_for_state",
  "message": "quiz is not allowed here",
  "next_action": "explain",
  "objective_id": "..."
}
```

モデルが受け取るのは `next_action` と、その段階のツールです。すべてのツールの一覧を渡すことはありません。

- `allowed_tools`：今の段階で実行できるツール。段階が変わると、同じ回答の中でも変わります。
- `offered_tools`：回答の開始時にモデルへ示すツール。`allowed_tools` に、次の段階を始める `mastery_quiz` と `mastery_explain` などを加えたものです。回答の途中では変えられないため、先に示します。

まだその段階でないツールを呼ぶと、`MasteryTurnPolicy.refusal` が、今使えるツールを返します。

## 6. まとめのカード

```text
state_id = module_summary
trigger  = module complete + no pending question + micro covered
display  = study only, not acknowledged
actions  = done | review | continue
owner    = POST /progress/{id}/module-summary/action
```

`continue`、`review`、`done` は API の操作です。チャットのメッセージを送ることも、モデルを呼び出すこともありません。カードを閉じた後でも、学習者が「続けて」と書けば次のモジュールが開きます。`review` は、そのモジュールで最も弱い項目を一問だけ出題します。最後のモジュールでは、次のモジュールがあるとは案内しません。

## 7. コンテキストの扱い方

```text
Per round: read this file + docs/project-memory.md first.
Per round: one small slice, at most 2 source modules.
Per round: record changed files, test command, PASS/FAIL, next single step.
Do not paste a whole chapter, full transcript, or all history into context.
Only current snapshot, current objective, and needed source snippets.
NOT RUN is not PASS.
```

## 8. 現在の段階

```text
P0-P2: DONE
P4a: deterministic tests + UI journey
P4b: model journey found a real terminal bug
     quality contract rejects a quiz twice -> finish guard demanded a card
     -> CAPABILITY_FINISH_REJECTED
P4c: quiz_blocked terminal path added
P4d: quiz success no longer overwrites wrong_reteach
P4m: pending card auto-opens and counts as a mastery card.
P4n: pending-card acceptance PASS.
P4u: single-spec journey PASS for review -> wrong -> wrong_reteach (13.4s).
P4v: single-spec journey blocked by test fixture binding.
P4 variant practice is now a formal state.
- study_quiz allows practice; practice -> variant_practice
- variant_practice allows practice and quiz
- mastery_practice only runs when "practice" is allowed, and writes
  control_state=variant_practice with tx.touch()
- live refusal outside quiz state PASS (study_explain -> explain)
- control tests 26/26
P5 narrow mastery turn PASS live.
- review request produced exactly 1 tool call (mastery_quiz)
- turn completed, pending card visible
- previous same flow: 26 calls with exec/glob/read/grep/pwsh
- state surface + 1 call/round budget active
```

- 一つの spec の中で review -> wrong -> wrong_reteach が PASS しました。
- reteach -> micro まで延長すると、quiz の前に失敗します。決定的に動作するツールのプロセスが path を一つも読み込まないためです（DEEPTUTOR_HOME と PathService の不一致）。
- 中核となる遷移は、実際のセッションで個別にはすでに合格しています。
- 業務コードは変更していません。固定データの再構築が必要です。

## 9. Next slice

```text
Replay the minimal model journey (review -> wrong -> reteach -> micro) and
check the blocked-quiz turn now ends gracefully instead of FINISH_REJECTED.
```


## 9b. 教科書のコーパスと授業の要約

```text
P6 corpus: PASS
- split files become documents/chapters/chunks
- base64 images stripped; chunks capped at 1200 chars
- document, chapter and chunk boundaries verified using a workspace

P7 brief: PASS
- objective -> 3-8 excerpts across files/chapters
- full/partial/none + missing terms + file/line locations
- partial expands once (same chapter, neighbours, syllabus)

P8 injection and checks: PASS
- brief injected in study_explain / wrong_reteach / study_restate
- since ADR 0060: from the chosen materials first (PDF and Office included), for every step
  that has an objective; the note on a card names only passages the tutor had this turn
- none: explicit "NO TEXTBOOK EVIDENCE", model-supplemented
- reteach structure check: definition/mechanism/example/confusion/exam
- explain prose marked when sections are missing
- choice answer must be supported by the brief
- corpus cache keyed by path + mtime + size

Tests: corpus 4/4, lesson brief 7/7, teaching structure 3/3,
control plane 31/31.
```

## 10. 対象外とすること

```text
No full rewrite.
No new question type or question bank page.
No model-owned state decisions.
No extra guard as a substitute for a transition rule.
No relaxed grading or skipped acceptance.
```
