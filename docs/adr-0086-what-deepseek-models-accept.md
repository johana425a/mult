# ADR 0086 DeepSeek の思考の強さは「なし、低、高、最高」で、画面には効く値だけを並べる

## 背景

2026-12-22 に本物の DeepSeek で「低」を選んで試すと、アプリが送った要求に強さが入っていませんでした。サーバーは DeepSeek のモデルを「考える／考えない」の 2 択として扱い、合わない値を黙って捨てます。DeepSeek の文書では、指定がないときの強さは「高」です。モデルの設定画面は、どのモデルにも同じ 7 つの強さを並べていたので、効かない値を選べました。

## 決定

- DeepSeek 自身のサービスの `deepseek-flash`、`deepseek-v4-pro` と、その後の版は、`none`、`low`、`high`、`max` を受け付けるものとして扱います（[Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode)、2026-12-22 に参照）。判断は `services/model_selection/reasoning.py` にあり、画面の一覧（`web/lib/reasoning-effort.ts`）も同じ表です。古い名前と、ほかの会社が提供する DeepSeek は、これまでどおりです。
- `glm-5.3` の `low`、`high`、`max` も、画面と同じようにサーバーが受け付けます。
- 保存した強さがモデルにないときは、捨てずにいちばん近い値を使います。ADR 0057 で決めた動きを、会話でも守ります。考えることを望む値が「考えない」に変わることはありません。
- モデルの設定画面には、そのモデルが受け付ける強さだけを並べます。強さが分からないモデルでは選べないようにし、「モデルの能力」で推論を「対応」にすれば選べることを、その場に書きます。会話のモデル一覧も、強さを英語の内部名ではなく画面の言葉で示します。

## 確認

`tests/test_deepseek_strengths.py`、`web/tests/reasoning-effort.test.ts`、`web/tests/provider-registry-workflow.spec.tsx`。

2026-12-22 に、修正したアプリから本物の `deepseek-flash` へ「低」で質問し、アプリの要求に `reasoning_effort: low` が入り、答えが返ることを確かめました。ほかの強さと `glm-5.3` は、本物では確かめていません。
