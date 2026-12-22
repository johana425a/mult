# ADR 0036 添付資料の全文を読む担当

## 背景

会話に資料を添付すると、モデルには一覧と、各資料の先頭 2,000 文字だけが届きます。DeepTutor では、回答の前に「Context Investigator」が全文を調べる前提で、一覧にも「全文は Investigator が確認する。ファイルを開き直さない」と書いていました。

Harness で動く会話では、この調査を実行しません（ツールの実行を Harness だけに任せるため）。代わりに `read_source` を渡していましたが、一覧の文はそのままでした。その結果、長い資料についての質問でも、モデルは残りを読む必要がないと受け取り、先頭だけを根拠に答えるおそれがありました。試験用モデルへの依頼を記録し、末尾の内容が一度も渡っていないことを確認しました。

また、`read_source` は最大 150,000 文字を一度に返すため、読める量の小さいモデルでは会話に収まりませんでした。

## 決定

| 動作 | 担当するモジュール |
|---|---|
| 一覧の文と、誰が全文を読むかの説明 | `deeptutor/services/session/source_inventory.py`（`for_answer_loop`） |
| `read_source` を渡した会話で説明を差し替える | `integration/harness_turn.py`（`_name_source_reader`） |
| 全文を分けて返す処理 | `deeptutor/tools/builtin` の `ReadSourceTool` |

- `read_source` を使える会話では、「…で終わるプレビューは先頭だけなので、答える前に自分で読む」と伝えます。使えない会話の文は変えません。
- プレビューに収まらない資料には、全体の文字数を示します。
- 一度に返すのは 30,000 文字までです。続きがある場合は、読んだ範囲と次の `offset` を末尾に書きます。

## 制限

- 添付した資料から取り出す文字は、これまでどおり合計 150,000 文字までです。超えた分は、本文に切り詰めたことを書きます。
- モデルが実際に最後まで読むかどうかは、実際のモデルでの確認が必要です。

## 確認

`tests/test_management_mastery.py` の `test_a_long_attachment_names_its_reader_and_is_read_to_the_end`
