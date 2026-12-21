# ADR 0007：習熟度の復習からの引き継ぎは一か所で管理する

## 背景

復習から学習への引き継ぎの情報が、次の三か所に保存されていました。

```text
session preferences: mastery_review_handoff
context metadata:    mastery_review_handoff
loop state:          review_handoff_pending / review_handoff_explained
```

API によるモードの切り替え、`mastery_mode` ツール、リクエストの準備処理、`mastery_quiz` が、それぞれ別の情報を読み書きしていました。その結果、次の二つの不具合が起きました。

- API は古いカードを消去したのに、次のターンが `review` のまま実行されました。
- 拒否された問題が `quiz_requested` を設定したまま残り、再試行が繰り返されて `CAPABILITY_FINISH_REJECTED` になりました。

## 決定

永続的な情報の管理元は、セッションの設定 `mastery_review_handoff` だけとします。

```text
writer: capabilities/mastery/binding.py
  remember_review_handoff(session_id, pending)
  review_handoff_pending(session_id)

readers:
  request_preparer -> context metadata (derived, rebuilt every turn)
  mastery_quiz     -> review_handoff_pending()
```

`loop_state.review_handoff_pending` は、同じターンの中だけで使うキャッシュです。正となる情報にはならず、ターンをまたいで残ることもありません。

API と `mastery_mode` ツールはどちらも `remember_review_handoff` を呼び出し、`mastery_review_handoff` に直接書き込むことはありません。`mastery_explain` も同じ関数を通じてこの情報を消去します。

## 影響

- 引き継ぎが正しく動かないときに確認する場所が一か所になります。
- 次のターンのモードが、API の判断と食い違うことはありません。
- 拒否された問題でも、同じターンの `quiz_requested` は消去されます。このフラグは永続化されません。
- モードの遷移を追加する場合は、`binding.py` を経由しなければなりません。

## 採用しなかった案

- 三つの情報を残して同期させる案：これこそが不具合の原因です。
- ループの状態を正とする案：ターンの終わりに消えるため、次のターンで引き継ぎの情報が失われます。
- コンテキストのメタデータを正とする案：いずれにしても設定から再構築されます。
