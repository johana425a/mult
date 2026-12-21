# プロジェクトの記録

公開版を保守するための作業手順と設計上の決定事項をまとめます。個人の作業環境や学習履歴は記録しません。

## 検証と変更管理

- Git のコミットは利用者の承認後に行います。明示的な依頼なしにプッシュしません。
- 実行中のバンドル、API、データベース、ブラウザーで結果を検証します。
- 検証は `error-test` 担当に依頼し、[検証手順](error-test-protocol.md) に従って未実施の経路を明記します。
- テストには合成データを入れた使い捨ての作業スペースを使います。

## 製品の構成

```text
DeepSteam desktop app
  Next.js frontend on 3792
  DeepTutor backend on 8011
  mastery_path capability
  session metadata in preferences_json
  mastery state in mastery.sqlite3
  chat history in chat_history.db
```

## コマンド

```powershell
# リポジトリのルートから検証用のインストール先を指定します。
$app = (Resolve-Path -LiteralPath (Read-Host "検証用のインストール先")).ProviderPath
& .\scripts\smoke_gate.ps1 -AppRoot $app

# 検証用に作成した合成データの使用量を集計します。
python .\scripts\token_usage_report.py --path .\tests\artifacts\usage.json --top 10
```

テスト用の作業スペースを初期化する場合は、合成データ専用のフォルダーを用意してください。次のコマンドは会話を削除し、回答待ちの状態を初期化します。

```powershell
python .\scripts\reset_test_workspace.py --workspace .\tests\artifacts\sample-workspace
```

## 長期的な決定事項

- `mastery_status` は簡潔にします。モジュールは要約だけを持ち、現在のモジュールだけが KP を持ちます。
- `ask-hint` のキャッシュキーは、path + kp:anchor + progress.version + prompt_version です。
- 復習から学習への引き継ぎには `mastery_review_handoff` を使います。学習では、小テストの前に必ず説明を行います。
- 主な流れは、個別学習、復習、解説、選択問題、採点、誤答時の補習、言い換え、章末の記述問題、進捗確認です。[ADR 0010](adr-0010-mastery-journey-state-machine.md) を参照してください。
- カードを投稿済みとして記録できるのは、ツールが成功した後だけです。`loop.py` は kwargs を組み立てるだけで、投稿済みの状態を勝手に作りません。
- 穴埋め式の問題はありません。長い回答には明示的な採点基準を使います。
- 小テストが拒否された場合は `quiz_requested` を消去し、終了ガードが繰り返されないようにします。
- 同梱の Chromium がない場合、Playwright はシステムの Edge を使います。
- ルールは `AGENTS.md` に、テストの手順は `docs/error-test-protocol.md` にまとめています。

## 参照先

```text
docs/adr-*.md                     decision records
docs/error-test-protocol.md       acceptance procedure
docs/failure-taxonomy.md          P1/P2/P3
docs/release-workflow.md          fast loop vs installer
tests/mvp/                        API/DB checkers
```
