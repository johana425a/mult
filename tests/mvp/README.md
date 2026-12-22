# MVP のテスト基盤

対象：利用者の操作の流れと状態の整合性です。「説明の出来がよいかどうか」は対象外です。

## 簡易確認の層を実行する

```powershell
python tests\mvp\test_smoke.py
```

起動中の DeepSteam が必要です。pytest で一括実行する場合、この確認は既定では省略されます。実行するには、接続先を `DEEPSTEAM_BASE_URL`（例：`http://127.0.0.1:8011`）に設定してください。

## review→study を確認する

合成データを入れたテスト用の作業スペースとセッション ID を指定します。以下の三つの確認で同じ変数を使用します。

```powershell
$workspace = (Resolve-Path -LiteralPath (Read-Host "検証用の作業スペース")).ProviderPath
$session = Read-Host "テスト用セッション ID"
python .\tests\mvp\check_handoff.py --workspace $workspace --session $session
```

終了コード 0 は次の状態を意味します。

```text
mode=study
review handoff cleared
first knowledge tool=explain
no quiz before explain
pending=None
```

この確認ツールは読み取りだけを行います。セッションや習熟度の学習経路を変更することはありません。

## スキップした問題を確認する

```powershell
python .\tests\mvp\check_pending.py --workspace $workspace --session $session
```

終了コード 0 は次の状態を意味します。

```text
mastery_skip_question ran
pending_question=None
```

## 保存された状態を確認する

```powershell
python .\tests\mvp\check_persisted_state.py --workspace $workspace --session $session --delay 1
```

終了コード 0 は、再読み込みの間に次の項目が変わっていないことを意味します。

```text
pending
focus
revision
mode
mastered count
```

標準ライブラリだけを使います。バックエンドは次のように変更できます。

```text
DEEPSTEAM_BASE_URL=http://127.0.0.1:8011
```

## 層

```text
L0 unit        policy, cache key, serializer
L1 API/DB      status, quiz, grade, skip, mode, handoff, hint, token A/B
L2 browser     Playwright journeys (added after the three slices pass)
L3 visual      screenshot / layout / a11y
L4 canary      nightly real-model sample
```

## 最初の三つの作業単位

1. **review → study**
   - 固定データに回答待ちの復習があります。
   - モードを切り替えます。
   - 以前の回答待ちが消えています。
   - 最初の知識ツールが `mastery_explain` です。
   - `mastery_quiz` は実行されていません。
2. **未回答の pending**
   - スキップします。
   - `pending_question` が空です。
   - 次のターンを進められます。
3. **再読み込み後の保持**
   - 回答するか、スキップします。
   - 再読み込みします。
   - `pending` / `mastery` / `path_revision` が引き続き一致しています。

## 状態の判定基準

読み取りだけを行い、書き込みはしません。

```text
sessions.preferences_json
turn_events.tool_call sequence
mastery_paths.state_json
```

## 規則

```text
fixtures are labelled as fixtures
a partial run is reported as partial
no business-code edits during verification
only the disposable test workspace
```
