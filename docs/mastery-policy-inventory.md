# 習熟度学習のターン方針の棚卸し（P0）

対象：習熟度学習の状態、許可される操作、許可されるツールを決めているすべての箇所。実行経路の統合に向けた、読み取りだけの棚卸しです。動作はまだ変更していません。

## 1. 現在の判断箇所

| 場所 | 決めている内容 | 問題点 | 処置 |
| --- | --- | --- | --- |
| `learning/control_plane.py::build_state` | 状態 ID、操作、阻害要因 | 正式な情報源 | KEEP（維持） |
| `learning/control_plane.py::transition` | 状態の遷移 | 正式な情報源 | KEEP（維持） |
| `learning/control_plane.py::apply_quiz_result` | quiz の結果による遷移、review と assess への振り分け | 正式な情報源 | KEEP（維持） |
| `capabilities/mastery/loop.py::pre_loop` | `MasteryStatusTool` を呼び出し、状態と授業の要約を挿入 | ツールを介して間接的に状態を組み立てている | REPLACE（policy の解決処理に置き換え） |
| `capabilities/mastery/loop.py::finish_instruction` | `mastery_control_state` と、review、カード、採点済みの各フラグを読み取る | 状態の二つ目の利用者 | READ（policy を読み取る） |
| `agents/loop/pipeline.py::_mastery_state_id` | ターンの開始時に状態を組み立て、ツールを絞り込む | 独立した組み立て | REPLACE（policy に置き換え） |
| `agents/loop/pipeline.py::MASTERY_STATE_TOOLS` | 状態 -> ツールの対応を直接記述 | 担当の重複 | DELETE（削除） |
| `runtime/agentic/tool_dispatch.py::_mastery_tool_allowed` | 呼び出し時の習熟度学習用ツールの固定の集合 | 状態を無視している。二つ目の担当 | REPLACE（policy.allowed_tools に置き換え） |
| `capabilities/mastery/tools.py::MasteryStatusTool` | `build_state` から組み立てた `control` を返す | 状態のスナップショットの担当 | READ（policy を読み取り、シリアライズする） |
| `capabilities/mastery/tools.py::MasteryQuizTool` | control を組み立て、`_review_scope_refusal` を呼び出す | 範囲のガードの重複 | DELETE（ガードを削除し、dispatch に任せる） |
| `capabilities/mastery/tools.py::MasteryExplainTool` | control を組み立て、`_review_scope_refusal` を呼び出す | 範囲のガードの重複 | DELETE（ガードを削除） |
| `capabilities/mastery/tools.py::MasteryAssessTool` | control を組み立て、`_review_scope_refusal` を呼び出す | 範囲のガードの重複 | DELETE（ガードを削除） |
| `capabilities/mastery/tools.py::MasteryPracticeTool` | control を組み立て、`"practice" in allowed_actions` を確認 | dispatch の外での操作の確認 | READ（policy を読み取る） |
| `capabilities/mastery/tools.py::MasteryReteachTool` | control を組み立て、`pending_action != "reteach"` を確認 | dispatch の外での状態の確認 | READ（policy を読み取る） |
| `capabilities/mastery/tools.py::MasteryModeTool` | control を組み立て、`_mode_switch_blocked` | 二つ目の状態の対応表 | READ（policy を読み取る） |
| `capabilities/mastery/capability.py::run` | `mastery_mode=True` を設定 | 入口のフラグであり、状態ではない | KEEP（受け渡し用として維持） |
| `capabilities/mastery/pipeline.py::run` | 会話ループの画面を引き継ぐ | Harness の経路ではツールの絞り込みを迂回できる | 必須：dispatch で policy を読み取る |

## 2. 見つかった判断の重複

### 状態を複数の場所で解決している

```text
MasteryStatusTool
MasteryQuizTool
MasteryExplainTool
MasteryPracticeTool
MasteryReteachTool
MasteryAssessTool
MasteryModeTool
agents/loop/pipeline.py::_mastery_state_id
```

一つのターンの中で `build_state` / `build_control_state` が独立して 8 回呼び出されていることが、「ある層は quiz と言い、別の層は assess と言う」という現象の構造的な原因です。

### ツールの許可を複数の場所で決めている

```text
agents/loop/pipeline.py::MASTERY_STATE_TOOLS
runtime/agentic/tool_dispatch.py::_mastery_tool_allowed
capabilities/mastery/tools.py::_review_scope_refusal
capabilities/mastery/tools.py::_mode_switch_blocked
```

呼び出し層は状態を知りません。pipeline の対応表は、Harness の経路でのターンの実際のコンテキストを知りません。そして、ツールのガードはその両方と矛盾しています。

### モードを複数の場所で決めている

```text
MasteryPathCapability.run sets mastery_mode
request_preparer propagates mastery_control_state
MasteryLoopCapability.augment_kwargs propagates _mastery_session_mode
quiz/assess re-check review scope
```

## 3. 目標とする単一の担当

```text
control_plane resolves state
        ↓
resolve_mastery_policy(progress, mode, brief) once per turn
        ↓
context.metadata["mastery_policy"]
        ↓
capability / pipeline / dispatch / tools read it
```

policy の項目：

```text
state_id
mode
objective_id
objective_name
pending_action
allowed_actions
allowed_tools
coverage
brief_hash
blockers
```

## 4. 維持・削除の一覧

KEEP（維持）：

```text
build_state
transition
apply_quiz_result
MasteryStatusTool (serialize policy, do not re-resolve)
capability mastery_mode flag (transport only)
```

DELETE（削除）：

```text
MASTERY_STATE_TOOLS
_mastery_tool_allowed static set
_review_scope_refusal
_mode_switch_blocked state map
quiz / assess / explain internal review-scope checks
practice internal allowed_actions check
```

REPLACE（置き換え）：

```text
_mastery_state_id -> read policy
each tool's build_control_state -> read policy.pending_action
dispatch static set -> policy.allowed_tools
```

## 5. 収集した証拠

現在のソースツリーでの検索件数：

```text
build_control_state   9
build_state           8
allowed_actions       4
_review_scope_refusal 4
_mode_switch_blocked  2
MASTERY_STATE_TOOLS   2
_mastery_tool_allowed 3
mastery_mode          22
control_state         44
```

これらの件数は削除の段階の基準値です。P4 の後には重複するガードは 0 件になり、`build_state` は制御層と policy の解決処理にだけ残る想定です。

## 6. 未解決のリスク

- Harness での実行では `mastery_mode` が引き継がれない可能性があります。dispatch は、その経路でも失われない受け渡し手段から policy を読み取る必要があります。
- 再割り当て（`mastery_switch`）とモードの変更では、policy を無効にする必要があります。
- `module_summary` と `next_module` には操作用のツールがありません。それでも policy は明示的である必要があります。
- 状態のペイロードは現在、`control` を自前で組み立てています。P1 の後は、二つ目のスナップショットを組み立てる代わりに、同じ policy をシリアライズするようにします。
