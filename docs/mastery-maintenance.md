# 習熟度学習の保守手順書

習熟度学習の画面を運用するための手順をまとめています。機能の開発計画ではありません。変更のたびに、また決まった周期で実行する必要のある作業です。

## 一つのコマンドで確認する

リポジトリのルートで検証用のインストール先と、合成データを含む使い捨ての作業スペースを指定します。以降の例は同じ PowerShell セッションで実行します。

```powershell
$env:DEEPSTEAM_HOME = (Resolve-Path -LiteralPath (Read-Host "検証用のインストール先")).ProviderPath
$python = Join-Path $env:DEEPSTEAM_HOME "runtime\python\python.exe"
$workspace = (Resolve-Path -LiteralPath (Read-Host "使い捨ての作業スペース")).ProviderPath
$userData = Join-Path $workspace ".deeptutor\data\user"
$db = Join-Path $userData "workspace\learning\mastery\mastery.sqlite3"
$history = Join-Path $userData "chat_history.db"
& $python .\scripts\mastery_health.py --db $db --history $history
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
8. Hand acceptance to the error-test subagent
9. Commit after PASS, never on NOT RUN
```

コマンド：

```powershell
& $python .\tests\r11\test_control_plane.py
& $python .\tests\r11\test_question_contract.py
& $python -I -B .\scripts\verify_runtime_identity.py
```

識別の確認は、初期設定ではバックエンドの読み込み順序を厳密に検査します。`--no-strict` は、読み込みのパスを意図的に調べる場合にだけ使ってください。

## 毎週行うこと

```text
1. Card drift audit on the active workspaces
2. Failure taxonomy counts
3. Runtime identity spot check
4. Token and tool-call P95
5. Review the latest error-test reports for NOT RUN items
```

カードのずれを監査します。

```powershell
& $python .\scripts\audit_mastery_cards.py $db $history
```

失敗の分類を監査します。

```powershell
& $python .\scripts\audit_turn_failures.py $history --since-days 7 --max-failed 0
```

冪等性を監査します。

```powershell
& $python .\scripts\audit_attempt_idempotency.py $history $db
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

ロールバックの予行演習には停止中の検証用データベースを使います。次の例では、既存のバックアップを上書きしないように新しい名前を付けます。

```powershell
$backup = "$db.$([Guid]::NewGuid().ToString('N')).bak"
Copy-Item -LiteralPath $db -Destination $backup
& $python -I -B .\scripts\verify_runtime_identity.py --db $db
& $python .\scripts\audit_mastery_cards.py $db $history
# 検証用のコピーを復元して再確認し、移行台帳を照合します。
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
