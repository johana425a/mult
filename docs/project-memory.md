# プロジェクトの記録

最終更新：2026-11-23

このファイルには、新しいセッションでも引き継ぐべき長期的な情報を記録します。安定した好み、コマンド、決定事項だけを簡潔に書いてください。現在の不具合はここではなく、課題管理か最新のテスト報告に記録します。

## 学習者の進め方

- 計画や断りではなく、実際の成果を求めています。
- Git のコミットは学習者の確認を得てから行います。明示的に頼まれない限りプッシュしません。
- ソースだけを根拠にした主張ではなく、実行中のバンドル、API、データベース、ブラウザーからの証拠を求めています。
- テストは `error-test` スキルを使って `错误测试` サブエージェントに任せます。
- 一部しか確認していない場合は `NOT RUN` または `PARTIAL` と報告し、`PASS` とは報告しません。
- テスト用のワークスペースは使い捨てです。テストを通すために実際の学習データを変更しないでください。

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
# fast dev loop
powershell -File E:\TEST\DeepSteam\scripts\dev_refresh.ps1 -Restart

# pre-commit gate
powershell -File E:\TEST\_github_mult\scripts\smoke_gate.ps1

# test workspace reset
python E:\TEST\_github_mult\scripts\reset_test_workspace.py `
  --workspace "E:\DeepSeek Harness\work area\生物学习资料\测试用文件"

# token usage
python E:\TEST\_github_mult\scripts\token_usage_report.py --top 10
```

## 長期的な決定事項

- `mastery_status` は簡潔にします。モジュールは要約だけを持ち、現在のモジュールだけが KP を持ちます。
- `ask-hint` のキャッシュキーは、path + kp:anchor + progress.version + prompt_version です。
- 復習から学習への引き継ぎには `mastery_review_handoff` を使います。学習では、小テストの前に必ず説明を行います。
- 主な学習の流れは `首页 → 个性化学习 → 复习到期/精通之路 → 复习 → 学习 → 讲解 → 选择题 → 判分 → 答错讲解 → micro → 复述 → 小章问答 → 看板` です。`docs/adr-0010-mastery-journey-state-machine.md` を参照してください。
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
C:\Users\jzl\.dsh\skills\error-test\SKILL.md
```
