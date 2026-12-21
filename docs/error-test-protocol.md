# エラーテストの手順

- 状態：運用中
- 適用対象：`error-test` サブエージェントと、すべての手動での検証
- テスト用ワークスペース：タスクで指定された使い捨てのワークスペース。実際の学習者のワークスペースは使いません。

## ルール

一部だけの結果に "passed" と書かないでください。報告には、実行した経路、実行していない経路、状態を人為的に作ったかどうかを正確に記載します。

## 0. 実行環境の識別

画面を操作する前に、実行中のプロセスが変更したファイルを使っていることを証明します。

変更したすべての Python モジュールについて、読み込まれたパスを出力します。

```powershell
python -c "import integration.harness_turn as m; print(m.__file__)"
python -c "import deeptutor.capabilities.mastery.tools as m; print(m.__file__)"
```

フロントエンドの作業では、次の両方を記録します。

```text
source root: upstream/DeepTutor/web
build output / runtime static directory
```

そのうえで、次の点を確認します。

```text
loaded module path == patched path
built bundle contains the changed component and locale keys
```

どちらかの確認に失敗した場合は `BLOCKED` と報告します。利用の流れは実行せず、ソースだけを根拠に通過と主張しないでください。

## 1. 環境を確認する

操作を始める前に、次の項目を記録します。

```text
version
workspace id / path
session / draft id
pending / focus / mastery revision
```

いずれかがタスクの内容と異なる場合は中止します。

## 2. 実際の経路で再現する

まず画面から操作します。

- ページを開く
- 実際のコントロールをクリックする
- 回答を入力して送信する
- 「この点だけ」、「続ける」、「スキップ」を使う
- 再読み込みする
- セッションを切り替える
- 永続化が対象に含まれる場合はバックエンドを再起動する

URL、セッションまたは下書き、ターン ID、利用者の入力文、ツールの呼び出し順を記録します。

## 3. 証拠の各層を確認する

### 画面

- 最初の画面での表示状態
- 空白、重なり、表示のずれ
- 無効になっている、または反応しないコントロール
- "not sent" や "generation failed" の表示

### API とツールの送信内容

- `mastery_status` の生の内容
- バイト数
- `next` / `pending` / `cohort`
- ツールの呼び出し順

### データベース

- `mastery.sqlite3`：回答待ち、注目中の項目、習熟度
- `chat_history.db`：ターンとツールのイベント
- セッションのメタデータ

### 実行時の状態

- `window.scrollY`
- `[data-chat-scroll-root].scrollTop`
- 要素の境界矩形
- コンソールと 4xx/5xx

### ターンの予算

同じターンの `turn_events` から、次の項目を記録します。

```text
model_calls
prompt_tokens
completion_tokens
total_tokens
tool_calls
card_posted (mastery_quiz / mastery_explain)
```

ルール：

```text
UI copy, progress, error mapping, or summaries must not add a model call.
A mastery turn above 60,000 prompt tokens is a performance defect.
A teaching turn that ends without its card is FAIL.
```

## 4. 通常の経路と例外的な経路を確認する

少なくとも次の場合を検討します。

```text
correct answer
wrong answer
empty answer
very short answer
skip
continue
refresh
session switch
revision change
process restart
stale running
double click / repeated submit
target score reached
light review after target
restate then assess
prose-only A-D question
raw i18n key / fallback failure text
history above 300K tokens
```

それぞれについて、実行したかどうかを記録します。

## 5. 失敗したら止める

1 回目が通過して 2 回目が失敗した場合は、`3/3` ではなく `1/2` と報告します。
一連の結果が揃って見えるように、後の回の結果を作り上げないでください。

## 6. 証拠を残す

次のものを優先して残します。

- スクリーンショット
- URL
- ターン ID
- 送信内容のバイト数
- ツールの呼び出し順
- 要素の位置とサイズ
- データベースのフィールド

これにより、「表示されなかった」場合と「表示されたがスクロールで見えなくなった」場合を区別できます。

## 6b. Playwright によるブラウザーでの利用の流れ

指摘が単なる状態の確認ではなく、実際の利用の流れに関するものである場合は、既存のブラウザーのテストを使います。

リポジトリのルートから、復習から学習への引き継ぎを確認する例です。テスト用のセッション URL を指定します。

```powershell
$env:MASTERY_HANDOFF_URL = Read-Host "検証用セッションのローカル URL"
Push-Location -LiteralPath ".\upstream\DeepTutor\web"
try {
    node .\node_modules\@playwright\test\cli.js test tests/e2e/mastery-handoff.audit.ts --project=ui-audit
} finally { Pop-Location }
```

ルール：

```text
a skipped test means "not run", never "passed"
capture trace and screenshot on failure
assert the same state in API/DB after the click
if the selector is missing, report it; do not fall back to text matching
```

`error-test` に渡す指示には、URL、仕様ファイル、期待するツールの呼び出し順、成果物のディレクトリを明記してください。


## 7. 報告を書く

検証記録は非公開の `tests/artifacts/` に保存します。公開する結果には合成データを使い、実際の入力文、端末上のパス、セッション ID は記載しません。

ファイル名：

```text
YYYY-MM-DD-HHmm-topic-version.md
```

構成：

```text
結論
実施した手順
証拠
合格した項目と失敗した項目
最も重大な問題
改善案
未確認の範囲
```

その後、報告の README を更新し、SHA256 を計算して、パスとハッシュを親に送ります。

## 8. 範囲の制限

```text
only the disposable test workspace
no business-code edits during verification
no deletion of real learning data
constructed state is labelled as fixture, never as natural behavior
every fixture mutation recorded and restored before the report
```

テスト用データの変更記録の項目：

```text
path_id
session_id
target_score
control_state
focus_objective_id
session mode
restored: yes/no
```

## 9. 既知の制限

この手順は、ブラックボックスでのエンドツーエンドの確認に、API とデータベースの調査、ソースコード上の原因箇所の特定を加えたものです。完全な回帰テストの基盤ではありません。報告では一つの経路だけを深く確認していることや、既知の確認漏れ、テスト用データのずれが時々含まれることがあります。自動テストによる網羅の代わりにはなりません。
