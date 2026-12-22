# ADR 0050 チャット画面の設定、調査の終わり、会話が属する画面

## 背景

出題・調査・図解の設定、調査レポート、別の画面から開いた学習の会話を、画面から順に使って見つけた不具合です。

1. **送信できない、または入力が消える。** 設定カードの「確定」を押すまで送信ボタンは無反応でした。一方で Enter キーは送信し、設定に触れていない調査の依頼は、説明もなく入力した文章ごと消えました。
2. **依頼に書いた問題数を無視する。** 「選択問題を二問」と書いても、設定欄の初期値で三問できました。
3. **調査が終わらないように見える。** 終わったレポートの表示は、再読み込みするまで「調査中」のままでした。入力欄も調査のままなので、レポートについての最初の質問が、新しい調査になりました。
4. **計画の JSON がそのまま見える。** 出題の過程を開くと、プログラム向けの `{"analysis": …}` が出ました。
5. **学習の会話がチャットで開く。** 問題集・ノート・記憶からのリンクは会話の ID しか持たないため、講座や閲覧の会話も `/chat` で開きました。そこでは大綱も資料もなく、送った文は講座の操作として扱われません。

## 決定

| 動作 | 担当するモジュール |
|---|---|
| 確定の手順をなくした設定カード | `components/chat/home/CapabilityConfigCard.tsx`、`ChatComposer.tsx`、`StandaloneComposer.tsx` |
| 調査の設定の初期値と復元 | `lib/research-types.ts`、`components/research/ResearchConfigPanel.tsx` |
| 依頼の文に書いた問題数 | `lib/quiz-count.ts`、`lib/quiz-types.ts` |
| 調査が終わったかどうか | `lib/deep-research-report.ts` |
| 計画の読みやすい表示 | `lib/plan-text.ts`（`TracePresentation.tsx` から使用） |
| 会話が属する画面への移動 | `hooks/useOwnSurface.ts`、`lib/mastery-session.ts` |

- 設定にはすべて初期値があり、いま見えている値を次の送信で使います。確定の手順はありません。
- 文に書いた問題数は設定欄より優先します。形式ごとの内訳を設定したときは、内訳を優先します。
- 保存した会話は `done` で終わりますが、進行中の画面はそれを会話に加えません。そこで、レポート本体の `result` と、終わりを示す `error` も終了とみなします。
- 計画は、説明の一文と題目の一覧だけを見せます。書いている途中や途中で切れた JSON は見せません。JSON でない文はそのままです。
- 会話が属する画面は、これまでどおり `sessionRoute` だけが決めます。`/chat` で開いた会話は、開いたときに一度だけ確かめて移動します。書いている途中や、別の画面へ移ったあとは動かしません。確かめられなければチャットで読めます。

## 確認

- 単体テスト: `tests/research-settings.test.ts`、`quiz-count.test.ts`、`deep-research-end.test.ts`、`plan-text.test.ts`、`capability-settings.spec.tsx`、`own-surface.spec.tsx`（いずれも `upstream/DeepTutor/web/tests`）。
- 実際の画面（Linux、模擬モデル）での結果は、このADRを含む Pull Request に記します。実際のモデルと Windows の実機では確認していません（NOT RUN）。
