# ADR 0023 画面ごとの読み込み量と遅延読み込みの担当

## 背景

`npm run perf:check` の予算を、共通の外枠（784KB / 390KB）、チャット、協作執筆、読書、習熟度の各画面が超えていました。最大の原因は、英語と中国語の翻訳カタログ全体を、すべての画面の最初のスクリプトに含めていたことです。ほかに、Markdown の解析器、思考アニメーションの描画処理、ほとんど開かれないタブ、作業スペースのエージェント専用の部品が、最初の読み込みに入っていました。

## 決定

| 動作 | 担当するモジュール |
|---|---|
| 翻訳カタログの取得（言語ごとの遅延チャンク。中国語のときは英語の代替表示も読み込む） | `upstream/DeepTutor/web/i18n/init.ts` の `ensureLanguage` |
| カタログが届くまでの表示（既存の「読み込み中」画面。設定の取得と並行して先に取得を始める） | `upstream/DeepTutor/web/i18n/I18nProvider.tsx` |
| 通常の Markdown 解析器の遅延読み込み（届くまでは同じ文章を書式なしで表示） | `components/common/MarkdownRenderer.tsx` |
| 読書画面の Web 記事用リッチ Markdown の遅延読み込み | `components/reading/TextUnitView.tsx` |
| 思考アニメーションの描画処理の遅延読み込み | `vendor/thinking-orbs/ThinkingOrb.tsx` |
| 相談タブと小テストの振り返りタブの遅延読み込み | `components/chat/home/SessionViewerPanel.tsx` |
| 作業スペースのやり取りの部品（チャットの入力欄からは読み込まない） | `components/education/DesktopWorkspaceInteractions.tsx` |

ブランドのロゴは静的な SVG なので、`next/image` ではなく `img` で表示します（`next/image` は SVG を最適化しません）。予算は引き上げず、共通の外枠の予算は再発を防ぐため 390KB から 160KB に下げます。

テストでは `tests/setup/rendered.ts` が `registerLanguageCatalogs` でカタログを事前に登録し、最初の描画から翻訳を確認できるようにします。アプリ本体はこの関数を使いません。

## 確認

`upstream/DeepTutor/web` で `npm run build` と `npm run perf:check`、`npm run typecheck`、`npm run lint`、`npm run test:unit`、`npm run test:node`（`tests/lazy-locale-catalogs.test.ts` を含む）、`npm run i18n:check`、`npm run contracts:check`、`npm run architecture:check` を実行します。実際のブラウザーと Electron での表示は別途確認が必要です。
