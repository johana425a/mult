# 習熟度学習の情報源の棚卸し（P0）

対象：それぞれ担当を一つだけ持つべき、次の四つの事実。

```text
session snapshot
question card payload
attempt
execution entry
```

この文書は、統合を行う前の現在の情報源を記録したものです。読み取りだけの棚卸しであり、ここでは動作を変更していません。

## 1. 現在の情報源

### セッションのスナップショット

| 項目 | 内容 |
| --- | --- |
| スナップショットのオブジェクト | `ControlState.to_dict()`（`control_plane.py`）。`MasteryTurnPolicy` ではありません |
| API | `GET /api/mastery-paths/state` が `control` と `has_pending_question` を公開します。カードの投影は `GET /api/mastery-paths/topics/{path_id}` の `pending_question` にあります |
| 画面 | `MasteryStudy.tsx` が `topic.control` を読み取ります。これは `_read_projection(progress, now=...)` から組み立てられます |
| 保存されている手がかり | `mastery_paths.state_json.control_state` |
| 既知の問題 | API と画面の値が一致するのは、時間による投影が動かない間だけです。両者は置き換え可能ではありません |
| 既知の問題 | 画面はカードのデータを、このスナップショットではなくメッセージのペイロードからも読み取っています |

`MasteryTurnPolicy` は、ツールの許可判定だけに使う別のオブジェクトです。`coverage` / `brief_hash` を持ち、`has_pending_question`、`summary`、`intent`、`estimated_minutes` は**持ちません**。API のスナップショットではありません。

スナップショットは次の項目に答えられる必要があります。

```text
state_id
pending_action
allowed_tools
objective_id
estimated_minutes
summary.due_count  (review_due only)
```

### 問題カードのペイロード

| 項目 | 内容 |
| --- | --- |
| 書き込み元 | `MasteryQuizTool` / `MasteryExplainTool` -> ツールの結果のメタデータ |
| 保存先 | `turn_events.metadata_json.tool_metadata.mastery_quiz / mastery_question` |
| 画面での読み取り | `lib/mastery-question.ts::readPosedQuestion()` が `tool_metadata.mastery_question` を読み取ります。`ChatMessageList` はそれを利用するだけです |
| 二つ目の複製 | `mastery_paths.state_json.pending_question` |
| 既知の問題 | カードはメッセージのペイロードから表示されます。`pending_question` だけを編集しても、ページは変わりません |

これは、選択肢が空のテストで確認された、情報源が二重になっている不具合です。

```text
state DB changed -> page unchanged
turn payload changed -> page changed
```

### 回答の試行（attempt）

| 項目 | 内容 |
| --- | --- |
| 書き込み元 | `MasteryGradeTool` / `MasteryAssessTool` |
| 保存先 | `mastery_interactions` + `mastery_events` |
| スケジューラーへの入力 | やり取りの結果 + 復習キュー |
| ターン単位のキー | `client_submission_id` は存在します（start-turn -> `turn_submissions`）が、習熟度学習のカードでの回答の送信とスキップはこれを**持ちません** |
| 試行単位のキー | `interaction_id` + `replayed` のみ |
| 既知の問題 | 一般的なターンの経路は冪等ですが、習熟度学習のカードの経路はこのキーの対象外です |

### 実行の入口

| 項目 | 内容 |
| --- | --- |
| 機能 | `MasteryPathCapability.run` |
| ループ | `MasteryLoopPipeline` -> `AgenticLoopPipeline.run` |
| Harness | 習熟度学習では無効（`harness_enabled() and not mastery_mode`） |
| policy の解決 | capability + pipeline の代替処理 + Harness の代替処理 |
| 既知の問題 | 通常の経路では解決は一度だけですが、解決の代替処理がまだ三つ残っています |

## 2. 見つかった矛盾

### 矛盾 A：スナップショットとカードのペイロード

```text
snapshot says review_due / quiz
snapshot already exposes pending_question
UI still renders turn_events tool payload
pending_question also exists in state_json
```

結果：スナップショットは開いているカードを持っていますが、画面はそれを無視します。スナップショットが正しくても、カードが古くなったり欠けたりすることがあります。

### 矛盾 B：回答の試行と pending_question

```text
attempt lives in mastery_interactions
pending question lives in state_json
```

結果：放棄されたやり取りや採点済みのやり取りと、回答待ちの質問とが食い違うことがあり、誤った採点や行き場のないカードが生じます。

### 矛盾 C：policy の三つの代替処理

```text
MasteryPathCapability.run
MasteryLoopPipeline.run
integration/harness_turn.run_pipeline
```

結果：「解決は一度だけ」という規則が守られるかどうかは、どの入口が最初に実行されたかに左右されます。

### 矛盾 D：画面が二つの保存先を読み取る

```text
control <- /api/mastery-paths/state
card    <- turn_events payload
```

結果：状態を変えるだけではページを修復できません。

## 3. 目標

```text
one snapshot per turn
one card payload per question
one attempt per submission
one execution entry per mastery turn
```

提案する規則：

```text
snapshot owns state + action + allowed tools
card payload owns the visible card (validated at write time)
attempt owns the learner's answer and idempotency key
turn_events is an audit log, not a second state store
```

## 4. 必要な決定

1. カードのペイロードをスナップショットからの投影にするのか、それともスナップショットが現在のカードのペイロードを持つのか。
2. `client_submission_id` は、start-turn の境界（`turn_submissions`）にすでに存在します。決めるべきなのは、習熟度学習のカードでの回答とスキップを同じキーに加えるかどうかであり、キーをどこで発行するかではありません。
3. `mastery_interactions` と `pending_question` は、一つの行なのか、二つの見え方なのか。
4. P0 の後に残してよい解決の代替処理はどれか。

## 5. P0 の受け入れ基準

```text
A card shown by the UI can be derived from one snapshot + one card payload.
Changing state alone does not leave a stale card.
Changing payload alone cannot bypass schema validation.
A repeated submit maps to one attempt.
```

状況：棚卸しは完了しました。統合はまだ始めていません。
