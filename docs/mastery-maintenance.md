# 習熟度学習の保守手順書

習熟度学習の画面を運用するための手順をまとめています。機能の開発計画ではありません。変更のたびに、また決まった周期で実行する必要のある作業です。

## 一つのコマンドで確認する

```powershell
& "E:\TEST\DeepSteam\runtime\python\python.exe" scripts\mastery_health.py `
  --db "<workspace>\.deeptutor\data\user\workspace\learning\mastery\mastery.sqlite3" `
  --history "<workspace>\.deeptutor\data\user\chat_history.db"
```

制御のテスト、質問の取り決めのテスト、実行環境の識別、カードのずれ、過去 7 日間の失敗の分類を実行します。いずれかの手順が失敗すると終了コード 1 で終了します。

## 変更のたびに行うこと

```text
1. Read docs/adr-*.md and docs/project-memory.md
2. Change one seam
3. Add or update a contract test
4. Sync runtime
5. Run unit tests
6. Run a real turn when the seam is user-visible
7. Record model_calls, tokens, tool_calls, card_posted
8. Hand acceptance to the 错误测试 subagent
9. Commit after PASS, never on NOT RUN
```

コマンド：

```powershell
$env:PYTHONPATH="E:\TEST\_github_mult\upstream\DeepTutor"
& "E:\TEST\DeepSteam\runtime\python\python.exe" tests\r11\test_control_plane.py
& "E:\TEST\DeepSteam\runtime\python\python.exe" tests\r11\test_question_contract.py
& "E:\TEST\DeepSteam\runtime\python\python.exe" scripts\verify_runtime_identity.py
```

識別の確認は、初期設定ではバックエンドの読み込み順序を厳密に検査します。`--no-strict` は、読み込みのパスを意図的に調べる場合にだけ使ってください。

## 毎週行うこと

```text
1. Card drift audit on the active workspaces
2. Failure taxonomy counts
3. Runtime identity spot check
4. Token and tool-call P95
5. Review the latest 错误测试 reports for NOT RUN items
```

カードのずれを監査します。

```powershell
& "E:\TEST\DeepSteam\runtime\python\python.exe" `
  scripts\audit_mastery_cards.py `
  "<workspace>\.deeptutor\data\user\workspace\learning\mastery\mastery.sqlite3" `
  "<workspace>\.deeptutor\data\user\chat_history.db"
```

失敗の分類を監査します。

```powershell
& "E:\TEST\DeepSteam\runtime\python\python.exe" `
  scripts\audit_turn_failures.py `
  "<workspace>\.deeptutor\data\user\chat_history.db" `
  --since-days 7 --max-failed 0
```

冪等性を監査します。

```powershell
& "E:\TEST\DeepSteam\runtime\python\python.exe" `
  scripts\audit_attempt_idempotency.py `
  "<workspace>\.deeptutor\data\user\chat_history.db" `
  "<workspace>\.deeptutor\data\user\workspace\learning\mastery\mastery.sqlite3"
```

`orphan_submissions` が 0 より大きい場合は、予約の記録にターンが一度も割り当てられなかったことを意味します。報告はしますが、自動では削除しません。

`--fail-on CODE` を指定すると、特定のコード（またはそれに対応付けられた分類）を判定基準にできます。

確認する項目：

```text
choice_without_options
placeholder_keys
non_choice_pending
card_payload_choice_without_options
card_payload_placeholders
historical_short_payloads
scanned_* counters
history_status
```

0 という結果に意味があるのは、`scanned_*` が 0 でなく、かつ `history_status=scanned` の場合だけです。

## 毎月行うこと

```text
1. Architecture review against ADR 0010/0011/0012
2. Migration and rollback rehearsal
3. Dead code and duplicate-owner removal
4. Test coverage gaps: contract, API, E2E, fault injection
5. Remove or resolve stale NOT RUN entries
```

ロールバックの予行演習：

```powershell
Copy-Item "<workspace>\...\mastery.sqlite3" "<workspace>\...\mastery.sqlite3.bak"
& "E:\TEST\DeepSteam\runtime\python\python.exe" scripts\verify_runtime_identity.py `
  --db "<workspace>\...\mastery.sqlite3"
& "E:\TEST\DeepSteam\runtime\python\python.exe" scripts\audit_mastery_cards.py `
  "<workspace>\...\mastery.sqlite3" "<workspace>\...\chat_history.db"
# restore the .bak and run both again; the ledger must be unchanged
```

## 不変条件

```text
one session snapshot
one current card payload
one attempt per submission
one execution entry
schema validation before persistence
idempotent skip and answer paths
runtime identity checked against installed copies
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

## 現在の未対応の点

```text
UI still renders the current card from turn_events;
the snapshot migration is decided but not implemented.
Frontend build identity and DB migration version are not yet in the
runtime identity script.
```
