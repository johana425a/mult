# ADR 0053 設定画面の言葉と状態

## 背景

学習者が自分の接続先を登録したあと、設定・サイドバー・返信の下に次の表示が出ていました。

- 自分で名前を付けた接続先が、どこでも英語の「Custom」と表示される。
- 画像確認に成功したモデルでも、接続の状態がいつまでも「读图 待验证」のままになる。
- 誰も実行しない「文本」の確認が、使えているモデルの横に「待验证」と表示される。
- 同じものを「提供方」「供应商」「提供商」「服务商」「厂商」の 5 通りで呼び、種類の名前と推論の強さは英語のまま表示される。
- 提供元を追加した直後の画面が途中から表示され、アドレスとキーの欄が見えない。
- 嵌入モデルのために追加した提供元では、画面の例どおりに `…/v1` を入力しても必ず失敗し、理由は英語の詳細にしかない。
- 使ったツールの一覧が `web_search` のような内部の名前で表示される。
- 嵌入と検索の確認は、アドレスを間違えると 30 秒以上待たせたうえ、一般的な失敗の文しか出さない。
- 読み上げと音声入力の失敗は「这一步这次没完成」としか表示されず、モデルが未設定でも録音したあとで失敗する。
- 自分の接続先に画像や音声のモデルを追加すると、アドレスが空の提供元ができる。画面はそれを知らせず、使うたびに失敗する。
- 使用量の表に `custom` や `OpenAICompatProvider`、「TTFT」「TPS」が並ぶ。
- 「学習進度」の画面は読書の補助機能だけを数えるのに、課程を何時間も学んだ学習者へ「近期学习操作 0」と表示する。
- 一般設定の先頭が「卸载 DeepSteam」で、最初に目に入る操作がアンインストールだった。

## 決定

- 接続先の呼び名は `provider_display_name`（`deeptutor/services/provider_registry.py`）だけが決めます。種類が「Custom」の接続先は、学習者が付けた名前で呼びます。名前がない場合だけ、画面が種類の名前を翻訳します。既知の提供元の名前は変えません。
- 名前は `ResolvedLLMConfig` と `LLMConfig` の `profile_name` で運びます。表示だけに使い、接続先の選択や送信内容には使いません。
- 画像確認の状態は、モデルの記録 `vision_verified` をそのまま返します。
- 確認する処理がない項目は、結果がないと表示せず、項目そのものを出しません。
- 中国語の画面では「提供方」に統一します。種類の名前は `web/lib/provider-branding.ts`、推論の強さは `web/lib/reasoning-effort.ts` だけが訳します。
- 提供元を追加したあとは、画面の幅に関係なく、新しい提供元の先頭を表示します。
- 提供元のアドレスは、嵌入モデルでも他と同じ形で入力します。`…/v1` のような基底のアドレスだけを `/embeddings` まで補い、具体的な接続先はそのまま使います。
- 使ったツールは、返信の経過と同じ言葉で表示します（`toolActionLabel`）。
- 確認ボタンは一度だけ接続し、理由の番号（`connection_failure_code`、検索では `address_missing`、`key_missing`、`address_wrong` も）を返します。文は画面が作り、内部の例外は表示しません。
- 読み上げ、音声入力、試聴の失敗の文は `deeptutor/services/voice/failure.py` だけが決めます。音声認識のモデルがないことは、録音を始める前に知らせます。
- アドレスがなければ動かない提供元（`providerLacksAddress`、`web/lib/provider-registry.ts`）は、モデルの画面で先に知らせます。画像と音声認識の確認も、アドレス、モデル、キー、上限のどれが原因かを返します。
- 使用量の表の提供元は `usageProviderName` が訳します。プログラムの部品名しか残っていない古い記録では、提供元を表示しません。
- 読書だけを扱う画面は「阅读进度」と呼び、課程の習得は「个性化学习」への案内にします。記録がない項目を 0 と表示しません。
- アンインストールは一般設定の最後に置きます。

## 確認

`tests/test_provider_display_name.py`、`tests/test_unified_model_connection.py`、`tests/test_embedding_provider_address.py`、`web/tests/connection-summary.spec.tsx`、`web/tests/model-test-failure.test.ts`、`web/tests/server-step-names.spec.tsx`、`web/tests/resolved-model.spec.tsx`、`web/tests/provider-branding.test.ts`、`web/tests/provider-registry-workflow.spec.tsx`、`web/tests/reasoning-effort.test.ts`、`tests/test_model_test_failure_code.py`、`tests/test_service_preview_reason.py`、`web/tests/settings-service-preview.spec.tsx`、`web/tests/reading-progress-page.spec.tsx`、`tests/test_voice_failure_reasons.py`、`web/tests/voice-recorder-errors.spec.tsx`
