# チャットと動画教材の処理

DeepSteam `2026.10.19-r11.6-settings` の構成に合わせ、DeepTutor `v1.6.14` と DeepSeek Harness `0.2.1-alpha.2` を組み合わせています。既存のセッションを扱えるように、両者をつなぐ処理を更新しました。

## 質問の送信から回答の保存まで

1. **DeepTutor が質問を受け付けます。** ワークスペース、教材、学習モード、言語の選択を保存し、許可された学習用ツールを内部の接続経由で公開します。Host と重複するツールは除外して、呼び出しが循環するのを防ぎます。
2. **リクエストごとにモデルを確定します。** ポータルは学習プロファイル、接続経路、認証情報の適用範囲、実際のモデルとその機能を照合します。DeepSeek の公式アダプターはアカウントと API キーに対応します。カスタム接続は共通の通信処理を使い、授業専用の経路は分けて扱います。
3. **アプリが管理する Harness Host が応答を生成します。** 通常の会話、教材の閲覧、学習の各画面で同じ Host を利用します。ファイル操作、コマンド実行、検索、追加質問、承認、履歴の管理、取り消しも Host が担当します。サブエージェントへの相談は個別に設定できます。Host が利用できないときは対処方法を表示します。
4. **回答と利用量をターンごとに保存します。** 再生成には現在のモデルを使います。送信失敗後の再送には、保存済みであれば元の接続先の公開識別子を使います。設定変更前の通信は完了を待ってから終了します。遅れて届いた回答が別の質問に適用されるのを防ぎます。

再生成、再接続、複数のウィンドウでの操作については、[会話の分岐と中断したタスクの復旧](chat-control-followup.md)を参照してください。

## 動画のログインと字幕の更新

Bilibili へのログインには、アプリのセッションと一つのログインウィンドウを使います。状態の確認が重なった場合は処理を共有し、アカウントの切り替え前に始まった確認結果は破棄します。字幕の更新先は選択中の教材とワークスペースに限定します。時間切れになった場合は再試行できます。

起動時の更新対象は HTTP キャッシュだけです。キャッシュの更新や Cookie の監視を開始できない場合もアプリは起動できます。

## 参照した実装

[DeepTutor の基準コミット](https://github.com/HKUDS/DeepTutor/commit/6cf793bd868ba5ecbe64722936d4be8fab5a01df)と [v1.7.7](https://github.com/HKUDS/DeepTutor/releases/tag/v1.7.7) 以降の変更を比較し、関連する処理を取り入れました。

| 参照先 | DeepSteam での対応 |
| --- | --- |
| DeepTutor [#641](https://github.com/HKUDS/DeepTutor/commit/d93e5ed83da16547b68d473b6753c638d94c0fce)・[#3053](https://github.com/HKUDS/DeepTutor/commit/aa7131718be0e24f3d3ffc403180460a616daddf) | 推論強度の検証と送信に同じ定義を使います。明示的な無効化は維持し、未指定の項目は送信しません。 |
| DeepTutor [#3162](https://github.com/HKUDS/DeepTutor/commit/7c41a3c84217444b25902efa8157d3c723c2c303)・[#3452](https://github.com/HKUDS/DeepTutor/commit/59136ce0fb9ad84a6d58324f0bc5c1ba452fc6f8) | 登録の取り消し時もデータベースの受付記録を保持し、対象行の状態を確定してから解放します。待機中の質問への回答は一度だけ処理します。 |
| [ツール引数の確定](https://github.com/HKUDS/DeepTutor/commit/636f522b4316b7be28e4ecf0e9ba470cb5672831) | タスクや教材の情報を含め、サーバー側で確定した引数の上書きを防ぎます。 |
| [動画の再生位置](https://github.com/HKUDS/DeepTutor/commit/07cf021d345e88840ec29cf7d31397f3b8a561a5)・[保存順序](https://github.com/HKUDS/DeepTutor/commit/11baf1e8bb33272d62e365089085500b2a8f907e) | 先頭の 0 秒を保持し、遅れて取得した配信情報を保存する直前に最新の再生位置を読み直します。ログインは Electron 側で処理します。 |
| [Harness Host の互換性](../integration/harness/README.md) | 空のメッセージや不正なツール引数を検出し、ログアウト時に該当アカウントの要求を取り消します。 |
| DeepSteam の[末尾処理](https://github.com/johana425a/mult/commit/cfbb410980511e31c9b2096450fa432857db2a37)・[履歴圧縮](https://github.com/johana425a/mult/commit/bc6dad91565e493046ab074c3b30e9e9828ac40d)・[重複表示](https://github.com/johana425a/mult/commit/8dec083ac54dad73388f4c6ba9c2b717d8e66614)・[利用量](https://github.com/johana425a/mult/commit/8c8494bb516bf489792e61edc1c2cf2ca084f3a6) | 配信中の表示と確定した回答を照合し、内部要約の混入と利用量の二重計上を防ぎます。 |

## ビルド後の確認

配布用の画面に変更を適用するスクリプトは、対応するビルドを判定して JavaScript の構文を確認します。別のビルドに適用する前に対象を再確認してください。実行環境を配置した Windows 版のルートで、Windows PowerShell から次のコマンドを実行できます。

```powershell
foreach ($script in 'patch_chat_controls.py','patch_chat_consent.py','patch_video_settings.py','patch_management_ui.py') {
    & '.\runtime\python\python.exe' -I -B -X utf8 (Join-Path 'scripts' $script) --check
    if ($LASTEXITCODE -ne 0) { throw $script }
}
```

ソースからビルドした画面では、`patch_video_settings.py` と `patch_management_ui.py` は同じ動作が含まれていると判定し、ファイルを変更せずに終了コード 0 で終わります（[修正履歴](../patches/README.md)）。上のコマンドは画面の変更を確認します。

### 会話の画面の修正はソースに含まれています

`patch_chat_controls.py`（v1〜v10 と、チャット画面・質問カードの修正）と `patch_chat_consent.py`（端末とデスクトップの操作を許可するカード）が配布用の JavaScript に加えていた変更は、すべて DeepTutor の Web ソースに取り込みました。主な実装は `features/chat/ChatStateAdapter.tsx`、`features/chat/model/chat-controls.ts`、`lib/workspace-access-views.ts`、`lib/chat-tool-scope.ts`、`components/chat/home/permission-card.ts` にあります。ソースから新しくビルドした画面には、これらの動作が最初から含まれます。

ソースからビルドした画面には目印となる文字列が含まれます。二つのスクリプトはこの文字列を見つけると何も変更せず、「既に含まれている」と表示して正常に終了します。`--check` を指定した場合も同じです。目印の一部だけが見つかった場合は、異なるソースが混在しているため処理を中止します。二つのスクリプトは、以前にインストールした r11.6 の画面を修正する場合にだけ使用します。各動作がソースから削除されていないことは `tests/test_chat_controls_source.py` と `tests/chat-controls-source.test.mjs` で確認できます。会話の動作は[オフラインでの確認手順](chat-control-followup.md#オフラインでの確認手順)に従って検証できます。実際のアカウント認証、有料サービス、公開ウェブ検索、オンライン動画の再生は別途確認が必要です。

デスクトップのコードを変えた場合は Electron のアーカイブを再作成します。Python の同梱パッケージと組み込みインタープリターのコピー、Host の統合用と実行用のコピーをそれぞれ揃えてください。以前の版に戻す際はアプリを完全に終了し、変更を比較してから対象のプログラムファイルだけを復元します。教材、学習記録、認証情報、プロファイルは保持してください。
