# r11 の回帰テスト

ここでは各機能を個別に確認します。公開の判断に必要なモデル接続、個別学習、教材の生成、全画面表示、候補版のインストールなどの確認手順は[公開前の確認項目](../../docs/release-gate.md)にあります。

## デスクトップ版の会話と操作権限

リポジトリのルートから、作業スペースの範囲、処理の追跡、通信と実行ポリシーを確認できます。

```powershell
node --test tests/followup-task-polling.test.mjs tests/management-scope.test.mjs desktop/policy.test.cjs desktop/transport.test.cjs integration/harness/test/execution_tasks.test.mjs
```

ソースのみの環境では、インストール済みの実行環境を必要とする項目がスキップされます。明示的に `--runtime` を指定した場合は、対象の実行環境が必要です。

Python の会話復旧と権限のテストには、`tests/test_threeway_*.py`、`tests/test_cross_session.py`、`tests/test_followup_replay.py`、`tests/test_harness_admission.py`、`tests/test_companion_wait.py`、`tests/test_workspace_jobs.py`、`tests/test_management_mastery.py` があります。DeepTutor の依存関係を用意し、対象のソースを優先して読み込んでください。

## 画面と生成結果

以下のテストは有料モデルを呼び出しません。TypeScript の型を取り除いて実行できる Node.js が必要です。既存の検証環境では Node.js 24 を使用しました。

```powershell
node tests/r11/test_prefetch_refill.mjs
node tests/r11/test_sidebar_view_state.cjs
python tests/r11/test_harness_result_contract.py
node tests/r11/test_compact_flow.mjs
node tests/r11/test_semantic_slide_layout.mjs
node tests/r11/test_table_layout.mjs
```

- 先読みでは並列数の上限、順序、準備済みデータの補充、失敗、中止を確認します。
- サイドバーでは React と JSDOM を使って表示状態の保持を確認します。DeepTutor のウェブ依存関係を用意してください。`DEEPSTEAM_WEB_TEST_DEPENDENCIES` に既存の `package.json` を指定すると依存関係を再利用できます。検査対象の実装にはこのブランチのものを使います。
- 結果の受け渡しでは、このブランチの DeepTutor を読み込み、Harness の応答だけを模擬します。結果の確定、表示の抑制、失敗、画面の識別、中止を確認します。
- レイアウトの確認では `@openmaic/generation` とその依存関係を先にビルドします。標準ではこのブランチの `dist/index.js` を読み込みます。`DEEPSTEAM_GENERATION_DIST` を使って成果物を再利用した場合は、ソースの一致を確認して記録してください。

`test_native_compact_draft.mjs <file>` と `test_chart_label_layout.mjs <directory>` は、利用許可を得た下書きを再生する任意のテストです。後者にはテスト内で指定された 3 ファイルが必要です。入力データは同梱していません。

## 設計レビュー

`run_review_checks.py` は 10 グループの終了コードと所要時間を記録します。必要な依存関係の版をそろえてから実行してください。`DEEPSTEAM_TEST_PYTHON` と `DEEPSTEAM_TEST_NODE` を省略すると、現在の Python と PATH 上の Node.js を使います。クラウドモデルへの接続は行いません。

インストーラーのグループには `runtime/review-build/InstallerReviewTests.exe` が必要です。`installer/DeepSteamSetup.cs` と `InstallerReviewTests.cs` を使い、`DEEPSTEAM_REVIEW_TEST` を定義してテストクラスを起動点にします。障害注入の処理は製品版から除外されます。必ず使い捨ての複製と一時的な登録先で実行し、使用中のインストール先を指定しないでください。

修復と更新のテストは実際の書き換え時に補助プロセスを停止します。ほかに読書位置、生成物の中身、実行と記録の整合性、タスクとスナップショットの寿命、OpenMAIC の教師設定を確認します。模擬応答と実際のモデルを使った結果は分けて記録してください。

公開ファイルの照合には `python scripts/verify_public_source.py` を使用します。生成済みの `dist`、依存関係の実体、ローカルの検査結果は公開対象から外してください。
