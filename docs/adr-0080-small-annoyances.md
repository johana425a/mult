# ADR 0080 エラーにならない使いにくさの担当

## 背景

学習者と同じ順序で全画面を操作し、失敗はしないのに使いにくい箇所を調べました。学習、チャット、設定の画面は、それぞれを変更中の作業が直します。この ADR は、残りの箇所で再現した次の問題を扱います。

- 文章作成で語を選んで「太字」や「見出し」を押すと、選んだ文章が見本の文字列に置き換わりました。
- 文章作成の幅が狭いと、題名の横の文字が一字ずつ縦に並び、ツールバーの右側は隠れました。
- 「全文 AI 編集」は Esc で閉じず、入力不足の知らせはウィンドウの後ろに出ました。「短くする」にも指示文の入力が必要でした。
- 埋め込みモデルがないと知識ベースを作成できませんが、理由は長い画面の一番下にしかありませんでした。
- 検索エンジン、付属の人格、付属のスキルの説明は、中国語の画面でも英語でした。
- 学習スペースのカードと、開いた先のページの名前が違いました（例：「学习记录」と「学习日志」）。
- コードブロックに複製ボタンがなく、「問題を報告」のボタンはページの文字に重なりました。

## 決定

| 動作 | 担当するモジュール |
|---|---|
| 書式ボタンとショートカットが原稿をどう変えるか | `features/co-writer/model/formatting.ts` |
| 文章作成の題名行に何を残すか | `features/co-writer/components/CoWriterWorkspace.module.css`（ウィンドウではなく作成欄の幅で決める） |
| ウィンドウを Esc で閉じる処理とフォーカス | `shared/ui/Dialog.tsx`（文章作成は独自の処理をやめる） |
| 埋め込みモデルがないときの案内 | `components/knowledge/CreateKbModal.tsx` |
| 付属の人格とスキルの説明を訳すかどうか | `lib/builtin-descriptions.ts` |
| 画面の名前と説明の訳 | `locales/zh/app.json`（カードの名前もこれに合わせる） |
| 名前のない原稿の表示名 | 画面側。サーバーの既定名 `Untitled draft` は `lib/co-writer-api.ts` で空にする |
| コードの複製 | `components/common/RichCodeBlock.tsx`（`lib/clipboard.ts` を使う） |
| 問題報告ボタンの位置と大きさ | `components/common/DiagnosticReporter.tsx` |

守る規則は次のとおりです。

- 書式は選んだ文章を必ず残します。同じ書式をもう一度押すと外れます。見出し、引用、箇条書きは行に付け、行を途中で分けません。
- 「短くする」と「書き足す」は、指示文が空なら既定の指示を送ります。資料を使うときは指示文が検索語にもなるため、入力を求めます。
- 学習者が書いた説明は訳しません。付属の説明の一覧に一致する文だけを訳します。
- 説明の英文をキーにするため、英文を変えるときは訳も同じ変更で直します。

文章作成にあった外部サイト（litewrite.ai）へのリンクは、行き先の説明がなく、この製品の機能でもないため削除しました。記憶ページの「記憶の図」に常に付いていた「新しい」という印も削除しました。同じ工作区を画面によって「通用工作区」「默认工作区」と呼んでいたため、後者にそろえました。

## 確認

- `web/tests/co-writer-formatting.test.ts`、`web/tests/co-writer-editing.spec.tsx`
- `web/tests/create-kb-embedding-notice.spec.tsx`
- `web/tests/interface-names.spec.tsx`、`tests/test_builtin_descriptions.py`
- `web/tests/rich-code-block.spec.tsx`、`web/tests/diagnostic-reporter-button.spec.tsx`
