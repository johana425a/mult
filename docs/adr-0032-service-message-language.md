# ADR 0032 本体のサービスが返す文の翻訳

## 背景

授業の作成、資料の読み取り、モデルの接続は、DeepSteam 自身のサービス（ポータル、モデル接続、資料リーダー、授業の生成）が英語の文で状態を返します。画面はその文をそのまま表示していたため、中国語の画面でも進み具合、警告、失敗の理由が英語になりました。文の一部に件数やページ名が入るため、通常の翻訳キーとしても引けませんでした。

また、授業の作り直しに成功しても前回の下書きの警告が残り、同じ警告が二か所に表示されていました。

## 決定

| 動作 | 担当するモジュール |
|---|---|
| サービスが返す文（英語のまま、ADR 0018） | `portal/`、`integration/`、`scripts/workspace_document_reader.py`、`upstream/OpenMAIC/lib/server` |
| 文を画面の言語にする | `upstream/DeepTutor/web/lib/service-message.ts` だけ |
| 訳文 | `locales/en/standalone.json` と `locales/zh/standalone.json` |
| 選んだ資料の範囲の表示 | `lib/source-range.ts` |
| 授業の警告の寿命 | `portal/app.py` の `lesson_warning` |

- サービスの英語の文を、そのまま翻訳キーにします。件数や題名が入る文は `SERVICE_MESSAGE_TEMPLATES` に型を登録します。
- 「; 」でつないだ複数の文は、分けて訳します。
- 訳のない文は変えずに表示します。提供元の説明やファイル名など、学習者に必要な内容を含むことがあるためです。
- 資料についての警告は授業に残します。下書きの警告は、その下書きを作った回だけのものとし、作り直すと外します。
- 進み具合の文には警告を繰り返しません。

## 確認

- `tests/test_portal_message_language.py` は、サービスのソースにある文をすべて集め、中国語の訳と型の登録があることを確かめます。新しい文を加えて訳を忘れると失敗します。
- `upstream/DeepTutor/web/tests/service-message.spec.ts`
- `tests/test_retained_review_draft.py`
