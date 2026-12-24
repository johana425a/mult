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
| 入力欄の権限の切り替え、バックグラウンド作業の一覧、確認のダイアログ | `components/chat/home/ChatComposer.tsx` |
| 知識ベースの一覧（接続、索引、アップロードの処理とは別のモジュール） | `features/knowledge/api/list.ts` |
| 回答の言語の一覧（設定画面の状態管理とは別のモジュール） | `features/settings/response-languages.ts` |
| 本文からリンクされていないファイルの判定（Markdown の解析器が要る。使うのはパートナーの画面だけ） | `components/common/unlinked-files.ts` |
| 協作執筆の見本の文章（画面の言語で。中国語の画面には中国語の見本） | `app/(workspace)/co-writer/page.tsx`、`sampleTemplate.ts` |
| 無くても画面が使える部品の取得（一度だけ取り直し、それでも届かなければその部品だけを省く） | `lib/optional-part.ts` |

ブランドのロゴは静的な SVG なので、`next/image` ではなく `img` で表示します（`next/image` は SVG を最適化しません）。予算は引き上げず、共通の外枠の予算は再発を防ぐため 390KB から 160KB に下げます。

テストでは `tests/setup/rendered.ts` が `registerLanguageCatalogs` でカタログを事前に登録し、最初の描画から翻訳を確認できるようにします。アプリ本体はこの関数を使いません。

## 2026-12-22 の追記

修正を重ねるうちに、チャットは 1,024KB、習熟度の学習画面は 1,006KB になり、上限（1,020KB、980KB）を超えました。予算は引き上げず、会話の最初には使わない部分を外しました。原因はどれも、小さな一つの値や関数のために大きなモジュール全体を読み込んでいたことです。

- 回答の言語の一覧のために、設定画面の状態管理全体を読み込んでいた（38KB）。
- 知識ベースの一覧のために、接続、索引、アップロードの処理を読み込んでいた（19KB）。
- パートナーの画面だけが使う判定のために、Markdown の解析器を読み込んでいた（55KB）。
- 保存済みの権限が確認できるまで何も表示しない切り替えのために、ダイアログとクラス名の結合処理を先に読み込んでいた（40KB）。

| 画面 | 以前 | 現在 | 上限 |
|---|---|---|---|
| チャット | 1,024KB | 853KB | 1,020KB |
| 習熟度の学習画面 | 1,006KB | 870KB | 980KB |
| 読書の会話 | 1,131KB | 996KB | 1,160KB |
| 協作執筆 | 319KB | 308KB | 320KB |

画面が最初から何を連れてくるかは `tests/route-loading.test.ts` がソースの import をたどって確かめます。ビルドを待たずに分かり、増えたときは経路も表示します。取得に失敗した部品は描画の途中で例外を投げ、画面全体を止めてしまいます。入力欄の中の部品は、`optionalPart` を通して読み込みます。

## 確認

`upstream/DeepTutor/web` で `npm run build` と `npm run perf:check`、`npm run typecheck`、`npm run lint`、`npm run test:unit`、`npm run test:node`（`tests/lazy-locale-catalogs.test.ts` を含む）、`npm run i18n:check`、`npm run contracts:check`、`npm run architecture:check` を実行します。実際のブラウザーと Electron での表示は別途確認が必要です。
