# 引き継ぎ資料（HANDOFF）　習熟度学習の強化、2026年12月12日

このリポジトリは DeepSteam / DeepTutor の作業のソースチェックアウトです。ローカルの作業スペースは廃止される予定のため、この文書を次の保守担当者への引き継ぎ資料とします。

## 引き継ぎ時点のブランチの状態

```text
branch: main
remote: https://github.com/johana425a/mult
local was ahead of origin/main by 321 commits
last local commit before handoff: cfce13d9 Serialize the browser card audit
```

実行環境、利用者のデータ、テスト用のデータベース、報告書、インストーラーの生成物は一度もコミットしておらず、このリポジトリには含まれていません。

## 修正していた内容

この作業では、ガイド付き学習（Guided Learning）と習熟度の学習経路を、会話を中心としたエージェントの画面から、明示的な取り決めを持つ学習システムへとまとめました。

```text
P0 single source of truth
P1 question/card schema contract
P2 answer replay idempotency
P3 runtime identity (modules, frontend build, schema ledger)
P4 contract / integration / browser / fault-injection tests
P5 observation: card drift, failure taxonomy, one-command health check
```

## 決定事項（ADR）

```text
docs/adr-0010-mastery-journey-state-machine.md
docs/adr-0011-card-payload-owner.md
docs/adr-0012-legacy-review-card.md
docs/adr-0013-open-card-owner.md
docs/adr-0014-schema-version.md
docs/adr-0015-submission-replay.md
```

習熟度学習の画面を変更する前に、これらを読んでください。要点は次のとおりです。

- 学習の流れは、明示的な一つの状態機械です。
- 開いているカードはスナップショットが担当し、`turn_events` は履歴の表示だけを行います。
- 選択式でない旧形式の復習カードは、次の明示的な操作で廃止します。
- スキーマの状態は `mastery_schema_migrations` の記録台帳で管理します。
- 同じ送信 ID の再送には元のターンを返します。失敗または取り消しになったターンは再試行できます。

## 実装の要点

### 開いているカード

```text
MasteryStudy passes pendingQuestion.question_id to ChatMessageList
ChatMessageList suppresses the event card with the same id
MasteryStudy renders the snapshot card (data-testid=mastery-pending-fallback)
```

代替のカードは `data-mastery-question-id` を持ちます。`pendingAlreadyRendered` のクエリは代替のカード自身を対象から外すため、代替のカードが自分自身を隠してしまうことはありません。

### 内容の取り決め

```text
review mode requires question_type=choice
choice requires >= 2 options
expected_answer must be a single A-D label present in the option labels
placeholders are rejected
```

`capabilities/mastery/tools.py` の `review_card_contract_error` と `choice_shape_error` で実装しています。

### 送信の冪等性

```text
masteryAnswer / masterySkip now receive a client_submission_id
answerInFlightRef prevents a synchronous double click
SQLiteSessionStore.reserve_submission dedupes by client_submission_id
BEGIN IMMEDIATE + busy_timeout serializes the reserve
failed/cancelled turns may start a new turn; completed/running replay returns it
```

### 旧形式のカード

```text
review + non-choice pending gets invalid_reason=legacy_non_choice_review_card
UI shows "这张复习卡是旧格式，不能作答。 [跳过并重卡并继续]"
skip?mode=review resets control_state to review_due in the same transaction
```

## 保守用のスクリプト

```text
scripts/verify_runtime_identity.py   module path, hashes, frontend build, schema ledger
scripts/audit_mastery_cards.py       choice/options/key/placeholder drift
scripts/audit_turn_failures.py       failure codes, families, uncoded failures, gates
scripts/audit_attempt_idempotency.py orphan reservations, duplicate attempts
scripts/mastery_health.py            one command for tests + identity + audits
```

リポジトリのルートで、同梱の実行環境の Python を使って実行します。

```powershell
& "<DeepSteam>\runtime\python\python.exe" scripts\mastery_health.py `
  --db "<workspace>\.deeptutor\data\user\workspace\learning\mastery\mastery.sqlite3" `
  --history "<workspace>\.deeptutor\data\user\chat_history.db"
```

引き継ぎ時点で、状態の確認は次のとおり合格しました。

```text
control tests                49
question contract tests      20
runtime identity             PASS
card drift                   PASS
idempotency                  PASS
failure taxonomy             PASS
```

## ブラウザーでの確認

```text
tests/mastery-card.audit.ts
```

カードが開いている実際のセッションが必要です。

```powershell
$env:MASTERY_AUDIT_URL="http://127.0.0.1:3792/learning/mastery/<path>/sessions/<session>?dt_workspace=<ws>"
npx playwright test tests/mastery-card.audit.ts --project=ui-audit
```

引き継ぎ時点で、スナップショットのカードが 10 秒間表示され続け、現在の質問 ID が一度だけ現れることを確認しました。

## 既知の問題と残っているリスク

```text
1. A model that fails the question contract twice can end a turn without a card.
   The learner sees a reply with no question. A user-visible retry closure is
   still missing.
2. provider_rejected can still happen; the UI copy is Chinese and retry is
   disabled, but the turn is lost.
3. Historical orphan reservations exist in workspaces (2 in the tested ones).
   They do not block use; audit reports them.
4. The real microbiology workspace was used for manual verification and its
   learning state/preferences were changed. No backup is part of this repo.
5. HTTP/WebSocket concurrent replay was not exercised. Service-level replay,
   concurrency, cross-connection reserve, live lease, expired lease, CAS loss,
   soft-delete and double-click were covered by unit/integration/manual tests.
6. Browser-level double-click assertion via WS frame capture did not work
   (frames not observable as text); the DB evidence for double click was
   obtained by the error-test subagent instead.
```

## テストデータの方針

`chat_history.db`、`mastery.sqlite3`、作業スペースの内容、報告書、スクリーンショット、インストーラーの ZIP、モデルの設定、認証情報はコミットしていません。監査を実行する前に、利用者自身のバックアップから作業スペースを復元してください。

## 今後の作業の検証の取り決め

```text
PASS / FAIL / NOT RUN / BLOCKED only
source-only change is not evidence
runtime must be checked against the installed copy
a card that does not render is FAIL
raw i18n keys or raw provider errors shown to the learner are FAIL
NOT RUN is never PASS
```

## 引き継ぎ時に行った整理

```text
removed the accidental "=ro" file
added this HANDOFF.md
committed all intended source/docs/tests
pushed main to origin
local project workspace was removed after the push
```

リポジトリでの作業を再開する場合は、次の資料から始めてください。

```text
docs/mastery-index.md
docs/mastery-maintenance.md
docs/adr-0010..0015
scripts/mastery_health.py
```

## 2026年12月21日の更新（r11.7）

上記の既知の問題 1 と 2 には、ソースで対処しました。

1. 質問の取り決めに二度違反したモデルが、カードのないままターンを終えることはなくなりました。`post_fallback_quiz` がカードを修復するか以前のカードを再利用し、`settle_finish` がそれを届けます（`capabilities/mastery/loop.py`、`tools.py`。テストは `tests/r11/test_mastery_card_recovery.py`）。
2. `provider_rejected` の場合は修復した内容で一度だけ再試行し、それでも失敗した場合は落ち着いた文言を表示して、再試行できる状態でターンを終えます（`services/llm/turn_recovery.py`、`tests/test_turn_recovery.py`）。

どちらも固定データの段階での証拠にとどまります。インストール済みのバンドル、実際の接続先、ブラウザーでの一連の操作については、引き続き `错误测试` による受け入れの実行が必要です。
