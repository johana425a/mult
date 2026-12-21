# ADR 0011：現在の問題カードはスナップショットが管理する

- 状態：承認済み
- 日付：2026-11-26
- 対象：習熟度学習の問題カードの投影

## 背景

習熟度学習の画面は、`turn_events.tool_metadata.mastery_question` に保存されたツールの実行結果から、回答待ちの問題カードを表示しています。同じ問題は `mastery_paths.state_json.pending_question` にも保存されています。片方を編集してももう片方は変わらないため、画面と状態が食い違うことがあります。

## 決定

**現在の**カードはサーバーのスナップショットが管理します。

```text
GET /api/mastery-paths/topics/{path_id}
-> control
-> pending_question  (when an open card exists)
```

`GET /api/mastery-paths/state` は `has_pending_question` を公開しますが、投影は含めません。公開用の投影は `/topics` の応答に含めます。

`turn_events` は引き続き監査ログであり、**過去の**カードの情報源です。画面は回答待ちの問題に `pending_question` を使います。スナップショットの行がない過去の履歴に限り、イベントの内容を代わりに使います。

`pending_question` には `expected_answer` と `explanation` を一切含めません。公開用の投影は `public_pending_question` が作成します。

## 影響

- 古い状態データベースが回答待ちのカードと食い違うことはなくなります。
- カードの履歴は引き続きイベントから表示します。
- カードを投影するには、P1 のスキーマ検証を通過する必要があります。
- 画面の移行は段階的に進めます。まず画面が `pending_question` を読めるようにし、次に回答待ちのカードを切り替え、過去のターンについてはイベントからの表示を残します。

## 採用しなかった案

- イベントの内容を正とする案：状態が変わった後に、画面が自力で表示を直せません。
- 二つのコピーを保存して同期する案：現在の食い違いそのものです。
- `pending_question` をそのまま公開する案：正解が漏れます。
