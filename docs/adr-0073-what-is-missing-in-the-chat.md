# ADR 0073 会話の画面は、足りないものと直し方を示す

## 背景

アプリを一通り使って、次の点を見つけました。

- 「ワークスペースアシスタント」の一覧に、チャットと個別学習のセッションも並びました。名前は番号だけで、開くと、モデル向けの英語の実行情報が利用者の発言として表示されました。
- 履歴を読み込めないとき、一覧に「会話はまだありません」と表示しました。履歴が消えたように見えます。
- モデル提供元が混雑（503、529）を返しても、「ネットワークが切れた」と表示しました。529 と 520 は再試行もしませんでした。
- モデルが接続されていないという案内に、接続画面への移動手段がありませんでした。
- 提案の生成は、接続できないモデルを 25 秒間繰り返し呼び出し、その間、読み込み表示が続きました。
- 会話で別のモデルを選んでも、入力欄のヒントと「AI 評価」は既定のモデルを使いました。既定のモデルに接続できないと評価は失敗し、接続できると、会話の内容が選んでいない提供元に送られました。
- 画像を読めないモデルにも「画像も合わせて判定してください」と伝え、画像は送りませんでした。モデルは見ていない画像を評価しました。反対に、画像の読み取りを確認済みの独自接続にも、画像を送りませんでした。
- 添付した Word、Excel、テキストを読めなかったとき、知っていたのはモデルだけでした。画面には何も表示しないので、ファイルを読まない回答が、読んだ回答と同じに見えました。PDF だけは失敗を表示しましたが、理由は英語のまま折りたたまれ、パスワードが必要なことも分かりませんでした。
- 長いファイルは、一回の質問に入る文字数（既定で合計 15 万字）で切りました。モデルには伝えましたが、利用者には伝えませんでした。モデルに伝えた全体の文字数も、二回切ると誤っていました。
- デスクトップアプリは、ページがクリップボードへ直接書き込む権限を断っていました。図のコード、ファイルのリンク、診断情報、接続用のコマンドなどの「コピー」ボタンは、押しても何も起きないか、失敗しました。回答のコピーだけは、別の方法に切り替わって動いていました。
- 教室の音声入力は、初期設定でブラウザーの音声認識を使います。Electron にはその画面側の機能だけがあり、認識するサービスがないため、いつも「ネットワークエラー」で終わりました。

## 決定

| 動作 | 担当するモジュール |
|---|---|
| アシスタント画面のセッション一覧と名前 | `integration/harness/workspaces.mjs` の `listSessions` |
| モデル提供元の失敗の分類 | `integration/model_failures.py` の `failure_details` |
| 会話に属し、ターンの外で行う依頼のモデル | `services/model_selection/conversation.py` の `conversation_llm_scope` |
| 見えない画像がある回答の評価 | `api/routers/quiz_judge.py` |
| 読めなかった添付ファイルの理由 | `utils/document_extractor.py` の `notice`。PDF の解析結果と合わせて決めるのは `services/session/attachment_parsing.py` の `reading_state` |
| その表示 | `web/components/chat/home/AttachmentProcessingStatus.tsx`、訳は `web/lib/service-message.ts` |
| 添付できないファイルの案内 | `web/features/chat/controllers/pending-attachments.ts` の `attachmentRejectionText` |
| 接続画面への移動手段 | `web/features/chat/messages/TurnEndLine.tsx` の `ConnectModelLink` |
| デスクトップアプリがページに許可すること | `desktop/main.cjs` の `setPermissionRequestHandler` と `setPermissionCheckHandler` |
| 教室の音声入力の失敗の文 | `upstream/OpenMAIC/lib/hooks/use-audio-recorder.ts` |
| 履歴を読み込めないときの表示と再試行 | `web/components/sidebar/SessionsNotLoaded.tsx` |

- 会話に属する依頼は、その会話で選んだモデルを使います。小さな依頼用のモデルを設定している場合、ヒントはそれを優先します。選んだモデルが使えないときは、別のモデルに替えません。ヒントは出さず、評価は理由を伝えます。
- 評価するモデルに画像を送れないとき（モデルが読めない、または保存した画像がない）は、見えない画像の枚数をモデルに伝えます。モデルは、評価が不完全かもしれないと書きます。この評価は正誤として記録しません。回答が画像だけのときは、評価せずに理由を伝えます。
- 添付したファイルを読めなかったとき、または途中までしか読めなかったときは、入力欄の上にファイル名、理由、直し方を表示します。画像も同じです。次の質問を送ると消えます。訳のない理由だけは、原文を「失敗の詳細」の中に示します。
- アシスタント画面には、その画面で始めたセッションだけを表示し、最初の依頼を名前にします。セッションがないときは、最初の依頼を送ると作成します。送れなかった文章は入力欄に残します。
- 提供元が 500、503、529 を返した場合は「混雑」とし、接続の問題とは分けます。どちらも再試行します。
- 履歴を一度も読み込めていないときは、そのことを表示し、5 秒ごとに読み直します。
- 「ホーム」は「新しい会話」に変えました。空の画面でだけ選択中になり、Ctrl+N でも開きます。
- 入力欄では、実行中のジョブがあるときだけ件数を表示します。通常のアクセス範囲はアイコンで示し、「コンピューター全体」は常に名前で示します。
- デスクトップアプリは、アプリのページに、クリップボードへの書き込みだけを許可します。読み取りは許可しません。
- 教室で音声認識のサービスがないときは、設定の「音声認識」でサービスを選ぶか、文字で入力するように伝えます。
- 削除の確認は Esc で取り消せます。最初の選択は「キャンセル」です。

## 確認方法

- `tests/test_requests_beside_a_turn.py`：ヒントと評価のモデル、見えない画像。
- `tests/test_turn_pictures.py`、`tests/test_user_journeys_backend.py`、`web/tests/attachment-processing-status.spec.tsx`、`web/tests/pending-attachments.test.ts`：読めない添付ファイルの理由と表示。
- `integration/harness/test/workspaces.test.mjs`、`tests/test_turn_recovery.py`、`web/tests/harness-workspace-agent.spec.tsx`、`web/tests/chat-small-annoyances.spec.tsx`、`web/tests/starter-suggestions.spec.tsx`、`web/tests/sidebar-lazy-history.spec.tsx`。
- `tests/release/test_fullscreen_policy.cjs`、`upstream/OpenMAIC/tests/deepsteam-speech-notice.test.ts`：クリップボードの権限と音声入力の文。クリップボードは、同じ版の Electron（44.7.0、Linux）でも確認しました。
- 実際の画面で、台本どおりに 503 を返すモデルを使い、表示を確認しました。
- インストールした Windows 版では確認していません（NOT RUN）。
