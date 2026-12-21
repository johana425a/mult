# ADR-0003：セッションを目標ごとの学習・復習のまとまりとして扱う

- 状態：承認済み
- 日付：2026-11-22
- 対象：習熟度のセッションとサイドバー

## 背景

`Start review` を押すたびに新しい下書きが作成されていましたが、セッションには目標、学習目標、種類、まとまりを示す情報がありませんでした。サイドバーには次のような項目が並んでいました。

```text
New conversation
New conversation
New conversation
```

利用者はどの会話がどの目標に属するのかを判別できず、古いセッションが誤って再利用されたり、統合されたりしていました。

## 決定

情報は既存のセッションの `preferences_json` に保存し、スキーマは変更しません。

```text
mastery_goal_id
mastery_kind            study | review
mastery_objective_id
mastery_group_id        goal:objective
mastery_created_reason  start_review | opening | user_new
```

`PUT /topics/{path}/sessions/{session}/context` がこれらの項目を書き込みます。汎用的な `New conversation` というタイトルは、学習目標の名前に置き換えます。サイドバーは `group_id` ごとにまとめ、各グループに最大 3 件のセッションを表示し、必要に応じて展開します。

`startMasteryReview` は下書きの URL に `mode=review`、`objective_id`、`objective_name`、`created_reason=start_review` を付けます。`MasteryStudy` は古いフォーカスの状態から推測せず、これらのパラメーターを使います。

## 影響

- 復習の下書きは、最初から正しい目標と学習目標のグループに入ります。
- 保留中の質問に回答すると、その質問のセッションを再利用します。
- 情報を持たない古いセッションは目標単位のグループに残り、"Historical session" と表示されます。削除はしません。
- グループの履歴は増えていきますが、3 行で折りたたむことで読みやすさを保ちます。
- 600 秒より前から `running` のままになっているセッションは、`idle` として報告します。

## 採用しなかった案

- データベースに新しい列を追加する案：既存のすべてのワークスペースで移行が必要になります。
- タイトルだけでまとめる案：タイトルは変わることがあり、目標を特定できません。
- 古いセッションを非表示にする案：履歴が失われ、再開できなくなります。
