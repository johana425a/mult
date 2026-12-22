# ADR 0053 設定画面の言葉と状態

## 背景

学習者が自分の接続先を登録したあと、設定・サイドバー・返信の下に次の表示が出ていました。

- 自分で名前を付けた接続先が、どこでも英語の「Custom」と表示される。
- 画像確認に成功したモデルでも、接続の状態がいつまでも「读图 待验证」のままになる。
- 誰も実行しない「文本」の確認が、使えているモデルの横に「待验证」と表示される。
- 同じものを「提供方」「供应商」「提供商」「服务商」「厂商」の 5 通りで呼び、種類の名前と推論の強さは英語のまま表示される。
- 提供元を追加した直後の画面が途中から表示され、アドレスとキーの欄が見えない。
- 一般設定の先頭が「卸载 DeepSteam」で、最初に目に入る操作がアンインストールだった。

## 決定

- 接続先の呼び名は `provider_display_name`（`deeptutor/services/provider_registry.py`）だけが決めます。種類が「Custom」の接続先は、学習者が付けた名前で呼びます。名前がない場合だけ、画面が種類の名前を翻訳します。既知の提供元の名前は変えません。
- 名前は `ResolvedLLMConfig` と `LLMConfig` の `profile_name` で運びます。表示だけに使い、接続先の選択や送信内容には使いません。
- 画像確認の状態は、モデルの記録 `vision_verified` をそのまま返します。
- 確認する処理がない項目は、結果がないと表示せず、項目そのものを出しません。
- 中国語の画面では「提供方」に統一します。種類の名前は `web/lib/provider-branding.ts`、推論の強さは `web/lib/reasoning-effort.ts` だけが訳します。
- 提供元を追加したあとは、画面の幅に関係なく、新しい提供元の先頭を表示します。
- アンインストールは一般設定の最後に置きます。

## 確認

`tests/test_provider_display_name.py`、`tests/test_unified_model_connection.py`、`web/tests/connection-summary.spec.tsx`、`web/tests/resolved-model.spec.tsx`、`web/tests/provider-branding.test.ts`、`web/tests/provider-registry-workflow.spec.tsx`、`web/tests/reasoning-effort.test.ts`
