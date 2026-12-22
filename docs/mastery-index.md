# 習熟度学習の開発資料の索引

最終確認日：2026-11-26。`mastery-health` による報告まで確認済みです。

長期にわたる習熟度学習の作業を一ページにまとめています。この画面に手を入れる前に読んでください。

## 決定事項

| ADR | 決定内容 |
| --- | --- |
| 0010 | 学習の流れは、明示的な一つの状態機械です |
| 0011 | 現在のカードはスナップショットが担当します |
| 0012 | 選択式でない旧形式の復習カードは、次の操作で廃止します |
| 0013 | 開いているカードはスナップショットが表示し、履歴はイベントが表示します |
| 0014 | スキーマの状態はマイグレーションの記録台帳で管理します |
| 0015 | 送信の再送には元のターンを返します |
| 0029 | 習得済みの判定には、学習者本人の証拠を必要とします |

## スクリプト

| スクリプト | 用途 |
| --- | --- |
| `scripts/verify_runtime_identity.py` | Python のハッシュ値、バックエンドの読み込み順序、フロントエンドのビルド、スキーマの記録台帳（任意） |
| `scripts/audit_mastery_cards.py` | 選択式、選択肢、正解、プレースホルダーのずれと、表示されたペイロード |
| `scripts/audit_turn_failures.py` | 失敗コード、分類、コードのない失敗、対象期間、判定基準 |
| `scripts/mastery_health.py` | テスト、実行環境の識別、二つの監査を一つのコマンドで実行 |

## 一つのコマンドで確認する

```powershell
python scripts\mastery_health.py `
  --db "<workspace>\.deeptutor\data\user\workspace\learning\mastery\mastery.sqlite3" `
  --history "<workspace>\.deeptutor\data\user\chat_history.db"
```

ブラウザーでの監査（カードが開いている実際のセッションが必要です）：

```powershell
$env:MASTERY_AUDIT_URL="http://127.0.0.1:3792/learning/mastery/<path>/sessions/<session>?dt_workspace=<ws>"
npx playwright test tests/mastery-card.audit.ts --project=ui-audit
```

## 不変条件

```text
snapshot: control + pending_question
open card: rendered once, from the snapshot
history card: from turn_events
attempt: one interaction, one grade
content: choice needs >=2 options and an A-D key in labels
no placeholders, no short review cards
skip: one transaction, one revision, no-op when already skipped
identity: installed module, matching hash, build == installed, ledger step
```

## 各段階の状況

```text
P0 single source of truth      done for the open card; history stays on events
P1 content contract            done: type/options/key/placeholder + UI guard
P2 idempotency                 answer carries the start-turn submission id
                               (verified at the card); replay not exercised;
                               skip is state-idempotent
P3 runtime identity            done: modules, frontend build, schema ledger
P4 test pyramid                unit + component + manual fault injection;
                               a browser E2E for the open card is still missing
P5 observability               done: card drift, failure taxonomy, health check
```

## 把握している未対応の点

```text
replay of one mastery answer is not exercised end-to-end
double-click E2E is not exercised
each workspace has historical orphan reservations; the test workspace's
latest one is the pre-fix double click, older ones are unexplained
```

2026-11-26 に修正し、再確認したもの：

```text
snapshot card now carries data-mastery-question-id (c5c2881c)
ADR 0013 no longer calls the history card read-only (c5c2881c)
--db without a value exits 2 (955ddbeb)
non-numeric --since-days/--max-failed exit 2 (a946864d)
health check with no database exits 2 and prints SKIP lines (12ad9814)
```

## PASS と見なさないもの

```text
source-only change
mocked-only path
fixture-only path
no card posted
raw i18n key or raw provider error shown
NOT RUN reported as PASS
```
