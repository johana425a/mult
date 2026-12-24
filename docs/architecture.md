# 5 つの画面で共有する Harness の実行基盤

DeepSteam では、学習と授業の各画面から、モデルの呼び出しとツールの操作を共通の Harness に依頼します。教材や授業に固有の処理は引き続き各画面のサービスが担当します。

```mermaid
flowchart TD
    A["チャット・個別学習・集中読書"] --> C["デスクトップ版のリクエスト変換"]
    B["OpenMAIC の作業画面・授業中の対話"] --> D["OpenMAIC のイベント変換"]
    C --> H["Harness のタスクとセッションを永続化"]
    D --> H
    H --> M["選択したモデルをターンごとに固定"]
    H --> G["汎用ツールと同梱の実行環境"]
    H --> T["利用範囲を限定した学習支援ツール"]
    H --> E["拡張機能の管理と修復の準備"]
    G --> F["検証済みファイルのプレビューとダウンロード"]
    T --> R["資料・講座・学習記録"]
    H --> P["イベントの保存・復旧・キャンセル"]
```

## 主な実装箇所

| 担当する処理 | ソースファイル |
| --- | --- |
| デスクトップ版の対話と画面ごとの変換 | [`integration/harness_turn.py`](../integration/harness_turn.py) |
| タスクの受付と永続化、所有者の確認、状態の照会、キャンセル、エラー処理 | [`integration/harness_execution.py`](../integration/harness_execution.py) |
| 公式 Harness の実行ループとツールの登録 | [`integration/harness/host.mjs`](../integration/harness/host.mjs)、[`workspaces.mjs`](../integration/harness/workspaces.mjs) |
| タスクの状態遷移とエラー情報の構造化 | [`execution_tasks.mjs`](../integration/harness/execution_tasks.mjs)、[`execution_errors.mjs`](../integration/harness/execution_errors.mjs) |
| 学習支援ツールとの接続 | [`surface_tools.mjs`](../integration/harness/surface_tools.mjs) |
| 許可のいらない計算 | [`calculator.mjs`](../integration/harness/calculator.mjs) |
| 一覧にするだけの命令の見分け | [`listing_commands.mjs`](../integration/harness/listing_commands.mjs) |
| モデルの提供元への接続（OpenAI 互換） | [`model_connections.mjs`](../integration/harness/model_connections.mjs) |
| 提供元のクラスから読み取る接続計画 | [`model_connection.py`](../integration/model_connection.py) |
| 提供元の失敗の名前と、頼み直しの判断 | [`model_failures.mjs`](../integration/harness/model_failures.mjs)、[`model_failures.py`](../integration/model_failures.py) |
| バックエンドが組み立てた要求の出口 | [`host_transport.py`](../integration/host_transport.py)、[`model_relay.mjs`](../integration/harness/model_relay.mjs) |
| Host のモデル呼び出しの計測と報告 | [`model_calls.mjs`](../integration/harness/model_calls.mjs) |
| 報告された呼び出しを利用記録に書く | [`model_usage.py`](../integration/model_usage.py) |
| 公式の価格表と一か月の上限 | [`model_prices.py`](../upstream/DeepTutor/deeptutor/services/llm/model_prices.py)、[`spending_limit.py`](../upstream/DeepTutor/deeptutor/services/llm/spending_limit.py) |
| 学習者の質問を最後に置く順番 | [`question_last.mjs`](../integration/harness/question_last.mjs) |
| 置き換わった古い状態を、後の要求から除く | [`superseded_context.mjs`](../integration/harness/superseded_context.mjs) |
| 複数のプロンプトが使う共通の決まり | [`shared_rules.py`](../upstream/DeepTutor/deeptutor/services/prompt/shared_rules.py) |
| モデルの安全確認が止めた部分を、後の要求から除く | [`declined_history.mjs`](../integration/harness/declined_history.mjs) |
| 前の回答を、いま質問するモデルが受け取れる形にする（思考、呼び出しの名前） | [`earlier_answers.mjs`](../integration/harness/earlier_answers.mjs) |
| 道具の結果と一緒に返す、モデル自身の思考 | [`kept_thoughts.py`](../integration/kept_thoughts.py) |
| OpenMAIC のイベント変換 | [`harness-agent.ts`](../upstream/OpenMAIC/lib/agent/runtime/harness-agent.ts) |
| 作業画面と授業の進行管理 | [`runner.ts`](../upstream/OpenMAIC/lib/server/agent-runtime/runner.ts)、[`director-loop.ts`](../upstream/OpenMAIC/lib/chat/pi/director-loop.ts) |
| Harness の再起動と状態ファイルの保護 | [`harness_recovery.py`](../integration/harness_recovery.py)、[`state_files.mjs`](../integration/harness/state_files.mjs) |
| 保存した会話を正しいフォルダーに置くこと | [`session_folders.mjs`](../integration/harness/session_folders.mjs) |
| ファイルの先頭にある UTF-8 の印を残すこと | [`marked_files.mjs`](../integration/harness/marked_files.mjs) |
| ウィンドウを開いている間に終わったサービスの再起動 | [`service-watch.cjs`](../desktop/service-watch.cjs) |
| 回答の根拠の検査と未確認の注記 | [`evidence_guard.py`](../integration/evidence_guard.py)、[`learner_record.py`](../integration/learner_record.py)（学習者の記録についての判定） |
| 学習者の指示の抽出と照合 | [`learner_requirements.py`](../integration/learner_requirements.py) |
| 会話をモデルの上限に収める要約 | [`compaction.mjs`](../integration/harness/compaction.mjs) |
| 認証付きの内部 API とファイルリンク | [`portal/app.py`](../portal/app.py) |
| 埋め込み授業画面のデータ保存 | [`deepsteam-local-pool.ts`](../upstream/OpenMAIC/lib/persistence/deepsteam-local-pool.ts) |
| 本文に書かれたツールの呼び出しと思考の読み取り | [`model_text_protocols.py`](../integration/model_text_protocols.py) |
| 記述の答えの意味による判定 | [`written_answer.py`](../upstream/DeepTutor/deeptutor/learning/written_answer.py) |
| 選んだ資料の読み取りと本文の保存 | [`whole_documents.py`](../upstream/DeepTutor/deeptutor/learning/whole_documents.py)、[`workspace_sources.py`](../upstream/DeepTutor/deeptutor/learning/workspace_sources.py) |
| 授業に使う教材の段落の選択 | [`lesson_brief.py`](../upstream/DeepTutor/deeptutor/learning/lesson_brief.py)、[`corpus_index.py`](../upstream/DeepTutor/deeptutor/learning/corpus_index.py) |
| OpenAI のモデルが受け付ける設定の判断 | [`openai_models.py`](../upstream/DeepTutor/deeptutor/services/llm/openai_models.py)、[`request_limits.py`](../upstream/DeepTutor/deeptutor/services/llm/request_limits.py) |
| Claude と DeepSeek のモデルが受け付ける思考の強さの判断 | [`effort_levels.py`](../upstream/DeepTutor/deeptutor/services/llm/effort_levels.py)、[`reasoning.py`](../upstream/DeepTutor/deeptutor/services/model_selection/reasoning.py) |
| アプリの決まりを各モデルの要求に入れる処理 | [`unified_model_runtime.py`](../integration/unified_model_runtime.py) |
| 会話で頼んだ予約の保存と実行 | [`service.py`](../upstream/DeepTutor/deeptutor/services/cron/service.py)、[`executor.py`](../upstream/DeepTutor/deeptutor/services/cron/executor.py) |
| 学習者の資料を調査レポートの出典にする処理 | [`readings.py`](../upstream/DeepTutor/deeptutor/agents/research/utils/readings.py)、[`citation_markers.py`](../upstream/DeepTutor/deeptutor/agents/research/utils/citation_markers.py) |
| 出題とレポートの各手順に渡す資料の選択 | [`turn_sources.py`](../upstream/DeepTutor/deeptutor/agents/_shared/turn_sources.py) |
| 会話に付けた資料の裏での読み取り | [`attachment_reading.py`](../upstream/DeepTutor/deeptutor/services/session/attachment_reading.py) |
| 資料の読み取りの待ち行列と、Python からの頼み方 | [`document_jobs.py`](../integration/document_jobs.py)、[`document_reader_call.py`](../integration/document_reader_call.py) |
| 資料の通読メモと、知識ベースの中の資料 | [`material_notes.py`](../upstream/DeepTutor/deeptutor/learning/material_notes.py)、[`knowledge_documents.py`](../upstream/DeepTutor/deeptutor/learning/knowledge_documents.py) |
| 裏で動く作業の台帳と、始めてよいかの判断 | [`background_work.mjs`](../integration/harness/background_work.mjs) |
| モデルの接続ごとの席と、会話を先にする順番 | [`background_seats.mjs`](../integration/harness/background_seats.mjs)、[`model_seats.mjs`](../integration/harness/model_seats.mjs) |
| 裏の作業の実行（Host の中と、DeepTutor の中） | [`background_runner.mjs`](../integration/harness/background_runner.mjs)、[`background_work.py`](../integration/background_work.py) |
| 本を書く各段階に渡す学習者の言葉と、章の長さ | [`brief.py`](../upstream/DeepTutor/deeptutor/book/brief.py)、[`lengths.py`](../upstream/DeepTutor/deeptutor/book/lengths.py) |
| テキストファイルの文字コード | [`text_encoding.py`](../upstream/DeepTutor/deeptutor/utils/text_encoding.py) |
| 知識ベースの一覧の変更と、追加したファイルの保存 | [`catalog_lock.py`](../upstream/DeepTutor/deeptutor/services/config/catalog_lock.py)、[`uploads.py`](../upstream/DeepTutor/deeptutor/knowledge/uploads.py) |
| 書き終えた回答と、小テストの問題の読み直し | [`answer_check.py`](../integration/answer_check.py)、[`second_look.py`](../upstream/DeepTutor/deeptutor/utils/second_look.py) |
| この環境で使える機能の判断 | [`capability_availability.py`](../upstream/DeepTutor/deeptutor/runtime/capability_availability.py) |
| 再生成が終わるまでの元の回答の保管 | [`replaced_answer.py`](../upstream/DeepTutor/deeptutor/services/session/replaced_answer.py) |
| サービスが返す文の翻訳 | [`service-message.ts`](../upstream/DeepTutor/web/lib/service-message.ts) |
| 保存するキーの保護 | [`secret_files.py`](../upstream/DeepTutor/deeptutor/utils/secret_files.py) |
| 旧版からの引き継ぎ | [`previous_install_migration.py`](../scripts/previous_install_migration.py)、[`previous-install.cjs`](../desktop/previous-install.cjs) |
| 会話から開いた画像と PDF の別ウィンドウ | [`file-window.cjs`](../desktop/file-window.cjs) |
| 途中経過をためずに画面へ届ける処理 | [`live_streams.py`](../upstream/DeepTutor/deeptutor/api/utils/live_streams.py) |
| テーマの色と風景 | [`globals.css`](../upstream/DeepTutor/web/app/globals.css)、[`scenic-themes.css`](../upstream/DeepTutor/web/app/scenic-themes.css) |
| 操作に伴う動き | [`interaction-motion.ts`](../upstream/DeepTutor/web/shared/ui/interaction-motion.ts) |
| 拡張機能と修復処理の管理 | [`extensions.mjs`](../integration/harness/extensions.mjs)、[`repairs.mjs`](../integration/harness/repairs.mjs)、[`repair_bundle.py`](../scripts/repair_bundle.py) |

OpenMAIC は Pi 互換のイベントを受け渡します。この対話処理では Pi 独自のモデル実行ループを追加で起動しません。共通化の対象は対話中のエージェントの呼び出しです。講座の生成・編集・再生と音声処理は各コンポーネントが担います。

言語モデルへの要求は、どの機能から出たものも Host から提供元に送ります。OpenAI 互換の会話は Host が要求を組み立て、ほかの要求はバックエンドが組み立てたものを Host がそのまま運びます（[ADR 0100](adr-0100-the-host-calls-the-model.md)）。資料の読み取りは一つの待ち行列を通り、中身が同じ資料は一度だけ読みます（[ADR 0103](adr-0103-one-reading-of-a-document.md)）。長い資料の読み取り、本、知識ベース、記憶の整理、パートナーの予約は、Host の台帳が順番と状態を管理し、作業の中身は DeepTutor が実行します（[ADR 0104](adr-0104-one-scheduler-for-background-work.md)）。

## 画面間で共有する処理規則

リクエストを受け付けると、呼び出し元の画面、会話とターンの識別子、ワークスペースの所有者、選択モデルの設定、構成の版、参照資料を記録します。過去のメッセージは文脈として読み込み、以前のツール呼び出しは再実行しません。推論に関する設定は、選択したモデルのアダプターが受け付ける値に変換します。

ファイル操作、検索、コマンド実行、文書作成の各ツールは直接登録します。ブラウザー、サブエージェント、スケジュール、計画、MCP などは必要に応じて読み込めます。登録状態、実行できる機能、テストで確認した挙動をそれぞれ記録します。Python と Node.js については、アプリが同梱の実行環境へのパスを明示します。システムの `PATH` に依存しません。

実行中は応答の逐次出力、ツールの動作、利用者への質問、キャンセル、最終結果を通知します。失敗時には取得できた範囲でエラーコード、処理段階、メッセージ、診断情報の参照先、再試行の可否を残します。コマンド実行に失敗した場合は終了コードと長さを制限した出力も保存します。空のディレクトリだけができた場合は成果物として扱いません。

## 資料・ファイル・学習記録

字幕取得ツールはサーバー側の記録をページ単位で読み出し、時刻と出典の識別子を保持します。学習時には書籍の原ページや図、動画の字幕、講座や会話の記録を参照できます。画面に見えている字幕や全ページの索引だけでは、資料全体の読み取りを確認できません。

生成ファイルを提示する前に、実在すること、内容が空でないこと、対応形式として解析できることを確かめます。デスクトップ画面では提示時の内容を固定するサービスを使い、OpenMAIC では対象ファイルに限定した署名付きダウンロードリンクを発行します。原資料の添付と生成文書には別々の表示を付けます。

学習要約、会話のアーカイブ、習熟度は別の記録です。要約で元の会話を上書きしたり、要約の生成だけで習熟と判定したりしません。再接続時は受け付け済みのタスクを再び購読し、リクエストの識別子と保存済みの状態を使って書き込みの重複を防ぎます。

r11.1 では終了時のイベント範囲を明示し、再起動後に学習の文脈を再接続する仕組みを加えました。完了した操作の識別子には保存済みの実行記録を返します。変更の成否が不明な場合は再実行を保留し、状態を照合します。子の教師エージェントは親が実際に使用した設定を引き継ぎます。

提示するファイルは内容のハッシュで識別し、検証時とダウンロード時に同じ容量の上限とハッシュを適用します。アーカイブの JSON には取得できたメッセージオブジェクトを残します。画面のテキストはその一部を表示したもので、操作や実行過程のすべてを復元できる記録ではありません。詳細は[レビュー後の対応と制約](review-remediation.md)にまとめています。

### 学習記録と「今日」の画面

採点した回答は、どの画面のものも `assessment_attempts` に追記します。復習日を決めるのは `SpacedRepetitionScheduler` だけです。「今日」の画面と授業の小テストも、この一つの記録を使います。

```mermaid
flowchart LR
    M["個別学習"] --> A["学習記録 assessment_attempts"]
    P["練習ページの復習"] --> A
    Q["授業の最後の小テスト"] --> O["ポータルの内部 API"]
    O --> A
    A --> S["復習日の計算"]
    S --> D["「今日」の画面"]
    A --> D
```

| 担当する処理 | ソースファイル |
| --- | --- |
| 「今日」に表示する内容（読み取り専用） | [`today.py`](../upstream/DeepTutor/deeptutor/learning/today.py) |
| 復習日の計算 | [`scheduler.py`](../upstream/DeepTutor/deeptutor/learning/scheduler.py) |
| 習得済みかどうかの判定 | [`policy.py`](../upstream/DeepTutor/deeptutor/learning/policy.py) |
| 問題ごとの復習状態 | [`storage.py`](../upstream/DeepTutor/deeptutor/services/practice/storage.py) |
| 授業の最後の小テスト | [`lesson-check.ts`](../upstream/OpenMAIC/lib/deepsteam/lesson-check.ts) |
| 授業の回答を学習記録に変える処理 | [`classroom_evidence.py`](../upstream/DeepTutor/deeptutor/learning/classroom_evidence.py) |

授業の回答をどの学習目標に結び付けるかは、ポータルが保存した授業の記録だけで決まります。ブラウザーや授業の側からは指定できません。

## 権限と保守

実行時にはワークスペース内への限定やフルアクセスなど、設定された権限に従います。アプリが管理する認証情報は専用サービスに保管します。拡張機能ごとに入手元、バージョン、依存関係を記録し、削除手順を用意します。自己修復では元に戻せる変更を別の領域に準備し、検証してから有効にします。隔離環境での修復テストが保証する範囲は、そこで試した変更に限られます。

Partner が回答を保存する際には、公開形式の結果辞書と正式な `RESULT` イベントを受け取ります。内部の `LoopOutcome` オブジェクトを直接渡すことはできません。r11 の追加修正ではこの受け渡しを復元し、失敗やキャンセルの区別とイベントの発生元を保持しました。

テストの根拠は[検証記録](validation.md)、ビルドの制約は[ソースの由来とビルド範囲](source-provenance.md)をご覧ください。

<a id="decision-records"></a>

## 決定記録の一覧

コードを変更する前に、関係する決定記録を確認してください。0019 と 0020 は二つずつあるため、ファイル名で区別します。

| 番号 | 決定 |
| --- | --- |
| 0001 | [習熟度の復習を開始する処理を一か所にまとめる](adr-0001-mastery-review-seam.md) |
| 0002 | [一律の基準ではなく目標得点からの見積もりを使う](adr-0002-target-score-projection.md) |
| 0003 | [セッションを目標ごとの学習・復習のまとまりとして扱う](adr-0003-session-metadata-and-grouping.md) |
| 0004 | [スクロール位置は会話表示が管理し、カードは管理しない](adr-0004-transcript-owns-scroll.md) |
| 0005 | [新しい問題を出すと古いカードを自動で破棄し、モデルが独自にスキップすることは認めない](adr-0005-pending-auto-skip.md) |
| 0006 | [出典の注記は検索結果から生成し、モデルには書かせない](adr-0006-retrieval-source-footers.md) |
| 0007 | [習熟度の復習からの引き継ぎは一か所で管理する](adr-0007-handoff-owner.md) |
| 0008 | [モードの変更は一か所で管理する](adr-0008-mode-change-owner.md) |
| 0009 | [ポイント別の補習を順番に網羅するキュー](adr-0009-micro-drill-queue.md) |
| 0010 | [習熟までの学習の流れを一つの明示的な状態機械で扱う](adr-0010-mastery-journey-state-machine.md) |
| 0011 | [現在の問題カードはスナップショットが管理する](adr-0011-card-payload-owner.md) |
| 0012 | [復習中の選択式でない旧形式のカードは次の操作で廃止する](adr-0012-legacy-review-card.md) |
| 0013 | [回答待ちのカードはスナップショットが、履歴はイベントが表示する](adr-0013-open-card-owner.md) |
| 0014 | [習熟度のスキーマの状態は移行台帳で管理する](adr-0014-schema-version.md) |
| 0015 | [送信の再送には元のターンを返す](adr-0015-submission-replay.md) |
| 0016 | [ターンが失敗したときに学習者に見せる内容は一つのモジュールが管理する](adr-0016-learner-failure-owner.md) |
| 0017 | [利用者に代わる操作の承認は一つのモジュールが決める](adr-0017-host-permission-owner.md) |
| 0018 | [公開版の地域設定とパッケージ取得先](adr-0018-public-defaults.md) |
| 0019 | [学習記録と復習アルゴリズムを一つにまとめる](adr-0019-one-learning-record.md) |
| 0019 | [インストーラーと起動画面の表示言語](adr-0019-launcher-languages.md) |
| 0020 | [旧版の学習データを新しい版へ移す](adr-0020-previous-install-migration.md) |
| 0020 | [最初の画面を「今日」にする](adr-0020-today-home.md) |
| 0021 | [授業の最後に小テストを置き、回答を学習記録に入れる](adr-0021-lesson-closing-quiz.md) |
| 0022 | [課堂の取り消し、退場、入力容量の担当](adr-0022-classroom-cancellation-and-capacity.md) |
| 0023 | [画面ごとの読み込み量と遅延読み込みの担当](adr-0023-web-route-loading.md) |
| 0024 | [調べていない回答を、確認済みのように見せない](adr-0024-evidence-before-claims.md) |
| 0025 | [Harness Host の復旧と状態ファイルの担当](adr-0025-host-recovery-and-state-files.md) |
| 0026 | [サイドバーの再マウントと動きの担当](adr-0026-sidebar-remount-and-motion.md) |
| 0027 | [使わない同梱ファイルをインストーラーから外す](adr-0027-unused-payload.md) |
| 0028 | [実行時に読み込むパッケージをビルドで確かめる](adr-0028-runtime-packages.md) |
| 0029 | [習得済みの判定には、学習者本人の証拠を必要とする](adr-0029-mastery-needs-real-evidence.md) |
| 0030 | [DeepTutor の中国語プロンプトと入力規則の担当](adr-0030-deeptutor-chinese-language.md) |
| 0031 | [学習者の指示を履歴から分けて届ける](adr-0031-learner-requirements.md) |
| 0032 | [本体のサービスが返す文の翻訳](adr-0032-service-message-language.md) |
| 0033 | [操作に伴う動きの担当](adr-0033-interaction-motion.md) |
| 0034 | [DeepTutor の修正を選んで取り込む方針](adr-0034-deeptutor-upstream-fixes.md) |
| 0035 | [個別学習の行程は、学習者が選んだとおりに進める](adr-0035-mastery-course-flow.md) |
| 0036 | [長い会話、途中の失敗、過去の回答の表示を担当するモジュール](adr-0036-long-conversations-and-turn-continuity.md) |
| 0037 | [添付資料の全文を読む担当](adr-0037-attached-source-reading.md) |
| 0038 | [回答待ちの問題を、会話の中に一枚の完全なカードで出す](adr-0038-open-question-card.md) |
| 0039 | [モデルが本文に書いた記法の読み取り](adr-0039-model-output-forms.md) |
| 0040 | [出題と調査レポートで、モデルの返答の乱れに耐える](adr-0040-quiz-and-research-replies.md) |
| 0041 | [予約した作業を、頼んだ会話の中で実行する](adr-0041-scheduled-tasks-in-conversations.md) |
| 0042 | [読む形に組み直す教材ファイル](adr-0042-reading-file-layout.md) |
| 0043 | [本を最後まで書き、読む人の手を消さない](adr-0043-book-generation.md) |
| 0044 | [選んだ資料を最後まで読む](adr-0044-local-documents-read-in-full.md) |
| 0045 | [モデルが書いたままの図を描く](adr-0045-drawings-as-models-write-them.md) |
| 0046 | [読めない資料と、応答しないベクトルサービスに耐える知識ベース](adr-0046-knowledge-base-reliability.md) |
| 0047 | [ノートを必ず残し、最後まで読む](adr-0047-notes-kept-and-read-in-full.md) |
| 0048 | [会話の横にある小さな会話は、一つの部品で実行する](adr-0048-side-conversations.md) |
| 0049 | [アプリを閉じても、答えていない質問に答えられる](adr-0049-open-questions.md) |
| 0050 | [チャット画面の設定、調査の終わり、会話が属する画面](adr-0050-settings-and-surfaces-in-chat.md) |
| 0051 | [読む画面の文字の並びと、スタイルを作る範囲](adr-0051-reader-text-layout.md) |
| 0052 | [授業を作る資料の図・範囲・容量](adr-0052-pictures-and-range-of-a-lesson.md) |
| 0053 | [設定画面の言葉と状態](adr-0053-settings-in-the-learners-words.md) |
| 0054 | [終了は必ず終わる](adr-0054-quitting-always-ends.md) |
| 0055 | [生成した画像と動画はその場で表示する](adr-0055-generated-media-is-shown.md) |
| 0056 | [チャットの Web 検索は、設定で選んだ検索サービスを使う](adr-0056-chat-web-search-with-the-learners-service.md) |
| 0057 | [OpenAI のモデルが受け付ける設定は、名前の版番号で判断する](adr-0057-what-openai-models-accept.md) |
| 0058 | [記述の答えは、言葉ではなく意味で判定する](adr-0058-written-answers-are-judged-by-meaning.md) |
| 0059 | [互動授業は、最後まで読み直した 1 本の授業として渡す](adr-0059-lessons-made-to-be-learned-from.md) |
| 0060 | [授業は選んだ教材から始め、カードには実際に読んだ箇所だけを載せる](adr-0060-lesson-sources.md) |
| 0061 | [短い補助呼び出しと活動欄の表示](adr-0061-small-calls-and-the-activity-list.md) |
| 0062 | [調査レポートのやり直し](adr-0062-research-report-retry.md) |
| 0063 | [テーマ色の半透明の指定を、画面に反映する](adr-0063-theme-colour-tints.md) |
| 0064 | [文字を変換している間のキーを、画面の操作にしない](adr-0064-keys-of-an-input-method.md) |
| 0065 | [問題バンクの答えと復習を、記録のとおりに示す](adr-0065-question-bank-answers-and-reviews.md) |
| 0066 | [表示の失敗を、その場所だけにとどめる](adr-0066-a-fault-stays-where-it-is.md) |
| 0067 | [消す前の確認を、アプリの中の画面で行う](adr-0067-questions-inside-the-app.md) |
| 0068 | [学習者の目で一通り使って見つけた、小さな困りごとをまとめて直す](adr-0068-a-learners-walk.md) |
| 0069 | [資料は裏で一度だけ最後まで読み、授業も画面も待たせない](adr-0069-materials-behind-the-turn.md) |
| 0070 | [個別学習も Harness で実行し、会話の画面を一つの動作にそろえる](adr-0070-study-turns-in-the-harness.md) |
| 0071 | [送っていない文章は、会話ごとに残す](adr-0071-unsent-messages.md) |
| 0072 | [学習の回答は、次にすることを必ず残して終わる](adr-0072-owed-question-cards.md) |
| 0073 | [会話の画面は、足りないものと直し方を示す](adr-0073-what-is-missing-in-the-chat.md) |
| 0074 | [途中で終わった文章を、完成した文章として扱わない](adr-0074-unfinished-text.md) |
| 0075 | [接続したエージェントの発言を失わない](adr-0075-connected-agents.md) |
| 0076 | [資料の状態で会話を止めない](adr-0076-documents-beside-a-conversation.md) |
| 0077 | [回答の中のファイルへのリンクで、会話から離れない](adr-0077-links-to-files-in-answers.md) |
| 0078 | [回答は、書かれたとおりに見せる](adr-0078-answers-as-written.md) |
| 0079 | [長い回答を書いている間も、画面を使えるようにする](adr-0079-writing-while-an-answer-grows.md) |
| 0080 | [エラーにならない使いにくさの担当](adr-0080-small-annoyances.md) |
| 0081 | [設定と授業の「次の一歩」をその場に置く](adr-0081-settings-where-the-learner-is.md) |
| 0082 | [Claude が受け付ける設定は、系統と版番号で判断する](adr-0082-what-claude-models-accept.md) |
| 0083 | [スキャンの文字は、紙面での位置も使って読む](adr-0083-scanned-pages-by-place.md) |
| 0084 | [アプリの決まりを、どのモデルにも必ず届ける](adr-0084-rules-reach-every-model.md) |
| 0085 | [名前とタイトルの数式は普通の文字で書く](adr-0085-plain-names.md) |
| 0086 | [DeepSeek の思考の強さは「なし、低、高、最高」で、画面には効く値だけを並べる](adr-0086-what-deepseek-models-accept.md) |
| 0087 | [学習者の資料を、調査レポートの出典として扱う](adr-0087-lectures-are-sources.md) |
| 0088 | [計算、知識ベースの検索、ファイルの一覧に、コマンドの許可を求めない](adr-0088-arithmetic-without-permission.md) |
| 0089 | [出題と調査レポートは資料を一度通して読み、各手順には必要なページだけを渡す。添付のスキャンは会話の裏で読む](adr-0089-only-the-pages-a-step-needs.md) |
| 0090 | [風景のある二つの明るいテーマ](adr-0090-scenic-themes.md) |
| 0091 | [キーは Windows のアカウントで保護して保存する](adr-0091-keys-sealed-for-the-windows-account.md) |
| 0092 | [資料の多い依頼では、一覧を名前で渡し、指示を途中で変えず、読んだ結果を短く返す](adr-0092-a-task-with-many-files.md) |
| 0093 | [質問をよく読んでから答えさせる](adr-0093-a-question-is-read-before-it-is-answered.md) |
| 0094 | [次の手順には、見つけた文をそのまま、余分を付けずに渡す](adr-0094-what-a-step-is-handed.md) |
| 0095 | [参考答案と解説は、学習者に渡す前にもう一度読む](adr-0095-a-question-is-read-again.md) |
| 0096 | [途中経過はすぐ届け、読んだ記録だけを既読にする](adr-0096-live-progress-and-read-marks.md) |
| 0097 | [記憶のページと小さな表示を学習者の言葉にする](adr-0097-pages-in-the-learners-words.md) |
| 0098 | [書き終えた回答をもう一度読み、間違いはその下で訂正する](adr-0098-an-answer-is-read-again.md) |
| 0099 | [学習目標の大綱と本の章立ては、資料を最後のページまで読んだメモから決め、使うページを覚える](adr-0099-plans-from-whole-materials.md) |
| 0100 | [モデルの提供元には Harness Host が直接つなぐ](adr-0100-the-host-calls-the-model.md) |
| 0101 | [失敗の名前と利用記録を一つにする](adr-0101-one-name-for-a-failure-and-one-record-of-use.md) |
| 0102 | [モデルの設定と、モデルへの共通の決まりを一か所に置く](adr-0102-one-place-for-settings-and-rules.md) |
| 0103 | [資料は一つの入口で一度だけ読み、全機能が同じ結果を使う](adr-0103-one-reading-of-a-document.md) |
| 0104 | [裏で動く作業は、Harness の一つの台帳が順番と状態を管理する](adr-0104-one-scheduler-for-background-work.md) |
| 0105 | [判定と途中の表示を、起きたとおりに書く](adr-0105-verdicts-and-steps-said-as-they-were.md) |
| 0106 | [消した授業は何も残さず、教室のホームの資料はアプリの中で読む](adr-0106-nothing-left-of-a-deleted-lesson.md) |
| 0107 | [新しい OpenAI のモデルには、決まりを会話の先頭で渡す](adr-0107-rules-in-front-of-the-conversation.md) |
| 0108 | [保存した会話は、Host が起動のたびに正しいフォルダーへ戻す](adr-0108-stored-conversations-in-their-folders.md) |
| 0109 | [本は、頼んだ人の言葉のとおりに書く](adr-0109-a-book-in-the-words-of-whoever-asked.md) |
| 0110 | [要求のたびに運ぶものを、必要な分だけにする](adr-0110-what-every-request-carries.md) |
