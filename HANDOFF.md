# 引き継ぎ資料（HANDOFF）　習熟度学習の強化、2026年12月12日

この文書には、習熟度学習の保守に必要な実装状況、検証手順、引き継ぎ時点の課題を記載します。

## 対象範囲

この記録は `main` ブランチに統合した習熟度学習の変更を対象にしています。検証用の実行環境とデータベースは各自で用意してください。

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
UI shows an explanation and offers to skip and request a new card.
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

検証用のアプリと使い捨ての作業スペースを用意し、リポジトリのルートから実行します。[保守手順書](docs/mastery-maintenance.md) の冒頭に、同梱の Python と検証用データベースを指定するコマンドがあります。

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

テスト用セッションで回答待ちのカードを開きます。依存パッケージを準備した後、リポジトリのルートで次のコマンドを実行します。

```powershell
$env:MASTERY_AUDIT_URL = Read-Host "検証用セッションのローカル URL"
Push-Location -LiteralPath ".\upstream\DeepTutor\web"
try {
    node .\node_modules\@playwright\test\cli.js test tests/mastery-card.audit.ts --project=ui-audit
} finally { Pop-Location }
```

引き継ぎ時点で、スナップショットのカードが 10 秒間表示され続け、現在の質問 ID が一度だけ現れることを確認しました。

## 既知の問題と残っているリスク

```text
1. A model that fails the question contract twice can end a turn without a card.
   The learner sees a reply with no question. A user-visible retry closure is
   still missing.
2. provider_rejected の後で再試行できず、処理が中断することがありました。
3. 監査では、ターンにひも付いていない過去の予約を報告します。既存の予約は動作を妨げません。
4. 手動検証によって学習状態や設定が変わる場合があります。検証には使い捨ての作業スペースを使用してください。
5. HTTP/WebSocket concurrent replay was not exercised. Service-level replay,
   concurrency, cross-connection reserve, live lease, expired lease, CAS loss,
   soft-delete and double-click were covered by unit/integration/manual tests.
6. Browser-level double-click assertion via WS frame capture did not work
   (frames not observable as text); the DB evidence for double click was
   obtained by the error-test subagent instead.
```

## テストデータの方針

監査用の作業スペースには合成データを使ってください。会話履歴、学習データベース、作業スペースの内容、報告書、スクリーンショット、モデル設定、認証情報は公開対象に含めません。

## 今後の作業の検証の取り決め

```text
PASS / FAIL / NOT RUN / BLOCKED only
source-only change is not evidence
runtime must be checked against the installed copy
a card that does not render is FAIL
raw i18n keys or raw provider errors shown to the learner are FAIL
NOT RUN is never PASS
```

## 保守を再開するときの参照先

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

どちらも固定データの段階での証拠にとどまります。インストール済みのバンドル、実際の接続先、ブラウザーでの一連の操作については、引き続き `error-test` による受け入れの実行が必要です。
