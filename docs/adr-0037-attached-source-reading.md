# ADR 0037 添付資料の全文を読む担当

## 背景

会話に資料を添付すると、モデルには一覧と、各資料の先頭 2,000 文字だけが届きます。DeepTutor では、回答の前に「Context Investigator」が全文を調べる前提で、一覧にも「全文は Investigator が確認する。ファイルを開き直さない」と書いていました。

Harness で動く会話では、この調査を実行しません（ツールの実行を Harness だけに任せるため）。代わりに `read_source` を渡していましたが、一覧の文はそのままでした。その結果、長い資料についての質問でも、モデルは残りを読む必要がないと受け取り、先頭だけを根拠に答えるおそれがありました。試験用モデルへの依頼を記録し、末尾の内容が一度も渡っていないことを確認しました。

また、`read_source` は最大 150,000 文字を一度に返すため、読める量の小さいモデルでは会話に収まりませんでした。

## 決定

| 動作 | 担当するモジュール |
|---|---|
| 一覧の文と、誰が全文を読むかの説明 | `deeptutor/services/session/source_inventory.py`（`_render_for_reader`） |
| 全文を分けて返す処理と、言葉で探す処理 | `deeptutor/tools/source_pages.py`（`ReadSourceTool` が使う） |
| 会話に付けられるファイルの形式。読める形式はすべて付けられる（EPUB の本も） | `web/lib/doc-attachments.ts` |
| ファイルを開いたときの表示。EPUB の本は、AI が読む本文を見せる。ファイルを開く 3 つの場所は、同じ種類をすべて表示する | `web/components/chat/preview/previewerFor.ts`、`SessionViewerPanel.tsx`、`FilePreviewDrawer.tsx`、`KbFilePreview.tsx` |

- 実行サービス（Harness）で動く会話では、「長さの書いてある資料は先頭だけなので、答える前に自分で読む」と伝えます。DeepTutor だけで動く会話の文は変えません。
- 短い資料（6,000 文字まで、合計 12,000 文字まで）は全文を載せます。長い資料には全体の文字数を示します。
- 一度に返すのは、モデルが受け取れる量の五分の一までです。24,000 文字より少なくはせず、150,000 文字より多くはしません（100 万トークンのモデルなら 150,000 文字、20 万トークンなら 40,000 文字）。続きがある場合は、読んだ範囲と次の `offset` を先頭に書きます。`query` を渡すと、一致する部分だけを位置と一緒に返します。
- 要約のように資料全体についての依頼では、最初から最後まで読むように伝えます。
- 元のファイルのワークスペース内の場所も示します。表の計算、図の確認、書き換えは、ファイルを扱うツールで行えます。
- 本文を取り出せなかった資料は、理由を示します（ADR 0034）。

## 制限

- 会話に保存する文字は、これまでどおり 1 つのメッセージで合計 150,000 文字までです。その続きと、合計に入らなかったファイルは、元のファイルから読むので、最後まで読めます。PDF では、裏で読んだ本文（[ADR 0069](adr-0069-materials-behind-the-turn.md)）を使います。元のファイルから読めないときは、保存した部分だけを渡し、その終わりに、元のファイルを開くように書きます。
- モデルが実際に最後まで読むかどうかは、実際のモデルでの確認が必要です。

## 確認

`tests/test_management_mastery.py` の `test_a_long_attachment_names_its_reader_and_is_read_to_the_end`、`tests/test_deeptutor_attached_files.py`、`web/tests/doc-attachments.test.ts`、`web/tests/file-previewer.test.ts`
