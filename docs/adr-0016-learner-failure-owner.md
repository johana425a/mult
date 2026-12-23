# ADR 0016：ターンが失敗したときに学習者に見せる内容は一つのモジュールが管理する

- 状態：提案中
- 日付：2026-12-21
- 対象：チャット、ガイド付き学習（mastery）、読書、書籍とパートナーのチャット、OpenMAIC の教室での対話

## 背景

失敗したターンは、互いに関係のない複数の経路で学習者に届いていました。`ChatMessageList` でのサーバーの文面に対する単純な部分文字列の照合（`turnErrorKey`）、ソケットの切断やサーバーに接続できないときの `ChatStateAdapter` による赤いエラー通知、セッション・モード・モデルのリクエストから中継される `error.message`、OpenMAIC の教室での `Error: …` の文面です。`CAPABILITY_FINISH_REJECTED` や `MASTERY_BINDING_CHANGED` などのコードや、提供元の英語のログの文が表示されることがありました。また、ターン ID を受け取れなかった開始処理では、入力欄が "answering" のまま残っていました。

## 決定

1. バックエンドの失敗コード（`metadata.error_code`、プロトコルの `metadata.reason`、サーバーの文面に含まれるコードの接頭辞）から学習者向けの種類への対応付けと、その種類の zh/en の文言は、`upstream/DeepTutor/web/lib/learner-failure.ts` だけが管理します。文言はロケールのカタログではなくこのモジュールに置くため、欠けた翻訳キーが表示されることはありません。ほかのモジュールでコードを文言に対応付けることはしません。
2. 一度だけ自動で再試行するか、止まった開始処理を解放するかの判断は、`upstream/DeepTutor/web/lib/turn-recovery-policy.ts` が管理します。`ChatStateAdapter` は既存の再送（Resend）の経路（`resendLastMessage` → `decideFailedTurnReplay` → 元の `client_submission_id` での再生成または再送）を通じてこの判断を実行するため、どの再試行にも ADR 0015 の冪等性が適用されます。
3. 自動の再試行は、リクエストのスナップショットごとに一度まで、かつ会話ごとに 1 分間に一度までとします。対象はその場で発生した失敗だけです。過去の失敗した会話を開いたとき、回答の一部が画面に表示されているとき（途中までの回答は残します）、停止の後、問題カードが回答を待っているとき、サーバーが `retryable: false` と返したときには行いません。
4. 回復しなかった失敗は、落ち着いた表現の一行をインラインで表示して終わります。再試行できる場合は再試行の操作を添えます。チャットの失敗経路ではエラー通知を表示しません。
5. OpenMAIC は別のアプリであるため、独自の小さな管理モジュールとして `components/chat/use-chat-sessions.ts` の `learnerChatErrorMessage` を持ちます。一度だけの自動再試行（`components/chat/classroom-retry.ts`）は、画面に何も表示されていない一時的な失敗で、サーバーがリクエストを受け付ける前の場合に限って実行します。
6. インストール済みの r11.6 のバンドルには、`scripts/patch_chat_controls.py` の v10 層で通知の削除を適用します。自動の再試行にはフロントエンドのビルドが必要です。
7. バックエンドとの取り決め：種類の判定では、`metadata.cause_code`（ターンの終了エラーと `protocol_error`）を、`error_code`、受付の理由（`protocol_error.metadata.reason` から得る `rejection_reason`）、文面のいずれよりも先に使います。文面の推測は古いサーバーのためだけに残します。汎用的なコード（`internal_error`、`rejected` など）は、文面に含まれる具体的なコードを優先します。名前の付いた原因は次のとおりです。`execution_source_context_changed` → source_changed、`mastery_binding_changed` → topic_changed（自動では再試行しません。学習者が新しいトピックを選んだためで、次の送信ではそのトピックを使います）、`capability_finish_rejected` → incomplete、`surface_tool_unavailable` → tool_unavailable（サーバーが再試行可能と返した場合だけ一度再試行します）、`harness_unavailable` → busy、`input_required` → input_required。`model_rate_or_quota_limit` は busy とします。ただし、サーバーが再試行不可としたか、利用枠を示した場合は usage_limit とします。
8. ターンの外で学習者の操作（読み込み、保存、開く、アップロードなど）が失敗した場合は、`error.message` ではなく `learnerActionErrorText` / `calmActionError`（lib/learner-copy.ts）を表示します。学習者向けに書いたメッセージは `LearnerFacingError` として送出します。`ToastViewport` はすべての通知を `calmToast` に通すため、どの呼び出し元が出した "error" の通知も落ち着いた表示になり、生の文面は置き換えられます。モデルや接続の設定画面では診断情報を引き続き表示します。
9. `lib/chat-send-guard.ts` は、React が再描画する前に届いた送信や再生成（Regenerate）の二つ目のコピー（ダブルクリック）を破棄します。最初のコピーのターンが終わった後の送信を止めることはありません。オフラインによる失敗は、ブラウザーの `online` イベントを待ってから一度だけ自動で再試行します。

10. Harness のタスクを伴うターンが失敗し、終了エラーに `task_id` がある場合は、`lib/turn-recovery-policy.ts` の `canContinueFailedTask` が「继续」（英語表示では Continue）の操作を許可します。操作は `continueCommand` の一言を学習者のメッセージとして送り、バックエンド（`integration/harness_execution.py` の `_RESUME_PHRASES`）が同じタスクを同じセッションで再開します。学習者が停止したターン、追加ラウンドの失敗、`retryable: false`、資料・トピック・アカウントの変更、利用上限では表示しません。
11. ワークスペースのエージェントの画面（`HarnessWorkspaceAgent`）も、同じ種類と文言を使います。以前は、キーの失効、混雑、拒否、空の応答、切断のどれでも、タスクが何も言わずに終わっていました。理由は Host の `turn/end` に記録されていましたが、画面が表示していませんでした。Host は `integration/model_failures.py` の文だけを渡し、コードは渡さないため、文から種類を判定します。停止したタスクには「已停止」と表示します。接続が戻ると、切断の知らせは消えます。

## 影響

- 新しいバックエンドのコードは `CODE_KINDS` に追加するだけで済みます。生成されたプロトコルの `TurnFailureCode` に種類が割り当てられていない場合は、`tests/learner-failure.test.mjs` が失敗します。
- 置き換えられた `turnErrorKey` と接続エラーの通知は削除します。

## テスト

`node --test tests/learner-failure.test.mjs tests/chat-user-journeys.test.mjs
tests/classroom-retry.test.mjs`、
`python -I -B tests/test_patch_chat_calm_failures.py`、および web パッケージ内の更新済みの vitest の仕様 `tests/chat-submission-clock.spec.tsx` と
`tests/chat/ChatWorkspace.smoke.spec.tsx` で確認します。ワークスペースのエージェントの画面は `web/tests/harness-workspace-agent.spec.tsx`、文から種類への判定は `web/tests/learner-failure-service.test.ts` で確認します。
