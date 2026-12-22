# ADR 0051 読む画面の文字の並びと、スタイルを作る範囲

## 背景

ADR 0042 で Word・Excel・スライドを見出しや表のまま読めるようにした後、実際の画面で次の問題が見つかりました。

- 表が 1 行につながって表示される。箇条書きに点がなく、添付ファイルのアイコンに色がない。
- 見出しが本文と同じ大きさで、見出しの下に 3 行分の空きができる。
- 同じ内容のファイルを別に保存すると、最初のファイルと同じ名前になり、区別できない。

## 決定

- Tailwind が読むフォルダーに `lib/`、`context/`、`hooks/`、`i18n/` を加えます。クラス名をそこだけで使うと、スタイルが作られず、エラーも出ませんでした。`web/tests/tailwind-content.test.ts` が、フォルダーの一覧と設定を比べます。
- 改行を描くかどうかは `web/lib/reading-line-breaks.ts` だけが決めます。見出し・画像・表・罫線は自身の余白を持つため、隣の空行を描きません。描かない改行も DOM には残します。保存済みのハイライトは文字の位置で決まるためです。
- 見出しの大きさは本文に対する比率で決め、読む画面の文字サイズに合わせて変わります。
- 位置の表し方は `web/lib/reading-place.ts` が決めます（「第 3 张幻灯片」「第 1 节 / 共 8」）。
- 別に保存したファイルは、追加したファイルの名前を持ちます。同じ名前のときは番号を付けます（`api/routers/reading.py` の `_copy_title`）。
- 読み上げる文字がないページでは、音声がないとは言わず、読む文字がないと伝えます。

## 確認

`web/tests/reading-line-breaks.test.ts`、`web/tests/reading-text-layout.spec.tsx`、`web/tests/tailwind-content.test.ts`、`tests/test_reading_file_layout.py`
