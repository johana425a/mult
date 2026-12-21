# 旧デスクトップ版の修正履歴

ここには 2026 年 10 月 15 日と 16 日に使用した修正用ソースを保存しています。いずれも当時のビルドに対してだけ使う履歴資料で、現在のビルド手順では実行しません。現在の実装と残っている課題については、[ソースの由来](../docs/source-provenance.md)と[対応状況](../docs/project-status.md)をご覧ください。

当時の一部の画面には対応するソースがなく、生成済みの Next.js ファイルを修正しました。対象のビルドを複製し、置換位置が一意であることと構文を確認して、ファイル名と参照先を更新しました。切り替え前のビルドは復旧用に保存しました。

## 現在のソースへの反映状況

2026 年 12 月 21 日に、各フォルダーの変更が現在のソースに含まれているかを確認しました。ソースからビルドすれば、下の表の動作はすべて含まれます。

| フォルダー | 当時の修正内容 | 状況 |
| --- | --- | --- |
| `20261015-first-run-polish/` | モデル未接続時の案内を赤字の警告から控えめな案内に変更。おすすめを生成できなかったときの中国語の文言を変更 | 移植済み。`components/common/UnifiedModelControl.tsx` と `locales/zh/{app,common}.json`。中国語の文言は現在の画面配置に合わせて調整しました |
| `20261015-icon/` | アプリのアイコン、ワードマーク、ファビコン | 不要。その後のアイコン刷新で置き換えられています（`web/public` と `DeepSteam.ico`） |
| `20261015-providers/` | 接続先の追加と、初回起動時の表示言語を OS に合わせる処理 | ソースに反映済み。`deeptutor/services/provider_registry.py` などと `scripts/initialize_deepsteam.py` |
| `20261015-sidebar-workspace/` | サイドバーから作業フォルダーを追加する機能（Ctrl+O） | 移植済み。`components/sidebar/SidebarAddWorkspace.tsx` を `SidebarShell.tsx` に組み込みました。失敗したときは赤字のエラーではなく落ち着いた案内を表示します |
| `20261015-ui-refresh/` | 配色、文字、パネル、フォーカス表示、接続先のアイコン | 配色はソースに反映済み（`app/deepsteam-theme.css`）。接続先のアイコン 14 点は移植済み（`public/provider-icons`、`sources.json`、`lib/provider-branding.ts`） |
| `20261016-dialog-fix/` | ページの表示アニメーションが残す変形のせいで、全画面ダイアログが上に切れる問題 | 移植済み。`app/globals.css` のアニメーションの保持方法を `backwards` に変更しました |
| `20261016-experience/` | 日時を表示言語で表示、Invidious の参照ボタンを非表示、ライブラリの行から作るコレクションに教材を最初から入れる | 移植済み。`lib/datetime.ts` の `interfaceLocale()` を各画面で使用、`AddMaterialsDialog.tsx`（デスクトップ版でのみ非表示）、`MaterialLibrary.tsx`。会話画面（`features/chat/`）の 2 か所は会話画面の移植作業で対応します |
| `20261016-harness-stop/` | 停止直後に送ったメッセージが「処理中」で拒否される問題 | ソースに反映済み。`integration/harness/workspaces.mjs` |
| `20261016-installer-mark/` | インストーラーのマークとインストール済みアプリの登録 | ソースに反映済み。`installer/DeepSteamSetup.cs` |
| `20261016-responsiveness/` | 作業フォルダー一覧の読み込み、停止直後の送信、タイトル生成、作業フォルダーの削除と一覧取得の高速化 | ソースに反映済み。`upstream/DeepTutor/deeptutor/` 以下と `integration/` 以下 |
| `20261016-transition/` | 起動画面から本体への切り替えアニメーション | ソースに反映済み。`desktop/main.cjs`、`preload.cjs`、`starting.html` |
| `20261016-walkthrough/` | サンプル授業の再利用と、内部メッセージを利用者の発言として表示しない処理 | ソースに反映済み。`portal/app.py` と `integration/harness/workspaces.mjs` |

## 生成済みファイルを修正するスクリプト

次の 2 つのスクリプトは、以前に配布したビルドだけを修正します。同じ動作は現在のソースに含まれています。

| スクリプト | 動作 | 移植先 |
| --- | --- | --- |
| `scripts/patch_management_ui.py` | 作業フォルダーのエージェント画面と会話の入力欄に、バックグラウンド作業の一覧、権限の選択と再読み込み、質問と権限確認のカード（ワンタイムの確認値付き）、計画モード、提出ファイルと変更の表示、セッションごとの下書き、移動したフォルダーの読み取り専用の履歴、24,000 文字の上限、実行を指定した停止を追加 | `components/education/AccessLevelControl.tsx`、`DesktopControls.tsx`、`HarnessWorkspaceAgent.tsx`、`lib/harness-workspace.ts`、`lib/workspace-agent-tasks.ts`、`lib/desktop-controls/` |
| `scripts/patch_video_settings.py` | Bilibili の字幕を取り込んだ後、ページを再読み込みせずに教材を更新（入力中の下書きと会話を保持し、注釈の編集を上書きしない）。DeepSeek Harness の設定画面で内蔵サービスの状態と委託の設定だけを表示 | `components/reading/workspace/BilibiliSubtitleControls.tsx`、`context/ReadingContext.tsx`、`lib/reading-api.ts`、`lib/reading-refresh.ts`、`components/settings/SubagentSettingsEditor.tsx` |

ソースからビルドした画面に対して実行すると、どちらも変更済みと判定し、ファイルを変更せずに終了コード 0 で終わります（`--check` でも同じです）。判定には、ソースだけが出力する印（`deepsteam-desktop-controls-v1` などの文字列）を使います。以前のビルドだけを修正対象とし、どちらにも当てはまらないビルドでは何も変更せずに中止します。

`integration/frontend/` のコンポーネントは、以前のビルドへの埋め込みとソースの両方で使います。ソース側の `web/lib/desktop-controls/` は `scripts/sync_desktop_controls.py` で生成するため、`integration/frontend/` を編集した後に実行してください。内容が一致しない場合はテストが失敗します。

確認用のテスト：

```
python -I -B -m pytest tests/test_source_ported_patches.py
node --test tests/source-ported-controls.test.mjs
```

異なるビルドに過去の修正を適用するときは、必ず対象を照合して復旧用の複製を確保してください。新規配布時には現行のインストーラーと、所有権を検査する登録・削除の手順を使ってください。
