# ADR 0057 OpenAI のモデルが受け付ける設定は、名前の版番号で判断する

## 背景

2026-12-22 に本物の GPT-6 で試すと、DeepSteam では接続テストも会話もすべて失敗しました。OpenAI の推論モデルかどうかを調べる一覧が 6 か所にあり、どれも `gpt-5` で終わっていたためです。GPT-6 には、受け付けない `temperature` と、道具を付けると拒否される Chat Completions を使っていました。

## 決定

- 判断は `services/llm/openai_models.py` の 1 か所にまとめます。モデル名の一覧ではなく、名前の中の版番号を読みます。`gpt-5` 以降はすべて推論モデルとして扱います。
- 思考の強さは、版ごとに OpenAI が受け付ける値だけを選べます。値は 2026-12-22 に OpenAI の返答で確かめました。受け付けない値が残っているときは、いちばん近い値を送ります。画面の一覧（`web/lib/reasoning-effort.ts`）も同じ表です。
- 「思考なし」も明示して送ります。省くとモデルは既定の強さで考え、短い題名の生成が空で終わります。
- 名前から分からないモデル（中継サービスや将来のモデル）のために、`services/llm/request_limits.py` が拒否の内容を読みます。サービスが名指しした設定（`temperature`、`max_tokens`、道具と思考の併用）だけを外して 1 回送り直し、同じ接続とモデルでは以後その設定を送りません。ほかの誤りはそのまま学習者へ伝えます。
- OpenAI 自身のサービスと Azure は Responses 形式で呼びます。そこでは、JSON での回答を頼む設定の名前が `response_format` ではなく `text.format` です。旧名のままだと OpenAI のライブラリが送る前に断るため、本、読書中の小テスト、翻訳、単語、図の作成が必ず失敗していました。`openai_responses/converters.py` の `add_chat_settings` が 1 か所で書き換えます。
- `json_object` は、入力の中に「JSON」という語がないと拒否されます。指示文の中だけでは足りません（2026-12-22 に確認）。そのため、入力の先頭に短い 1 行を添えます。形式を受け付けないサービスでは、形式だけを外して 1 回送り直します。Responses 形式に対応する設定がないもの（`stop`、`seed` など）は送りません。

## 確認

`tests/test_openai_model_limits.py`、`web/tests/reasoning-effort.test.ts`。`tests/test_json_answers_over_responses.py` は、送る内容を OpenAI のライブラリの本物の引数一覧と照らします。本物の `gpt-6-luna`（強さ low）で、接続テスト、会話、道具の呼び出し、題名、個別学習を確かめました。Azure OpenAI は本物では確かめていません。
