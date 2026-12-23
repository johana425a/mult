# ADR 0073 会話の画面は、足りないものと直し方を示す

## 背景

アプリを一通り使って、次の点を見つけました。

- 「ワークスペースアシスタント」の一覧に、チャットと個別学習のセッションも並びました。名前は番号だけで、開くと、モデル向けの英語の実行情報が利用者の発言として表示されました。
- 履歴を読み込めないとき、一覧に「会話はまだありません」と表示しました。履歴が消えたように見えます。
- モデル提供元が混雑（503、529）を返しても、「ネットワークが切れた」と表示しました。529 と 520 は再試行もしませんでした。
- モデルが接続されていないという案内に、接続画面への移動手段がありませんでした。
- 提案の生成は、接続できないモデルを 25 秒間繰り返し呼び出し、その間、読み込み表示が続きました。

## 決定

| 動作 | 担当するモジュール |
|---|---|
| アシスタント画面のセッション一覧と名前 | `integration/harness/workspaces.mjs` の `listSessions` |
| モデル提供元の失敗の分類 | `integration/model_failures.py` の `failure_details` |
| 接続画面への移動手段 | `web/features/chat/messages/TurnEndLine.tsx` の `ConnectModelLink` |
| 履歴を読み込めないときの表示と再試行 | `web/components/sidebar/SessionsNotLoaded.tsx` |

- アシスタント画面には、その画面で始めたセッションだけを表示し、最初の依頼を名前にします。セッションがないときは、最初の依頼を送ると作成します。送れなかった文章は入力欄に残します。
- 提供元が 500、503、529 を返した場合は「混雑」とし、接続の問題とは分けます。どちらも再試行します。
- 履歴を一度も読み込めていないときは、そのことを表示し、5 秒ごとに読み直します。
- 「ホーム」は「新しい会話」に変えました。空の画面でだけ選択中になり、Ctrl+N でも開きます。
- 入力欄では、実行中のジョブがあるときだけ件数を表示します。通常のアクセス範囲はアイコンで示し、「コンピューター全体」は常に名前で示します。
- 削除の確認は Esc で取り消せます。最初の選択は「キャンセル」です。

## 確認方法

- `integration/harness/test/workspaces.test.mjs`、`tests/test_turn_recovery.py`、`web/tests/harness-workspace-agent.spec.tsx`、`web/tests/chat-small-annoyances.spec.tsx`、`web/tests/starter-suggestions.spec.tsx`、`web/tests/sidebar-lazy-history.spec.tsx`。
- 実際の画面で、台本どおりに 503 を返すモデルを使い、表示を確認しました。
- インストールした Windows 版では確認していません（NOT RUN）。
