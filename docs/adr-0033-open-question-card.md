# ADR 0033 回答待ちの問題を、会話の中に一枚の完全なカードで出す

## 背景

ADR 0013 は、回答待ちの問題をスナップショット（`topic.pending_question`）から表示すると決めました。実際の画面では、スナップショットには問題文と選択肢しかなく、画面下の簡単な一覧として表示されていました。会話の中の完全なカードは同じ ID なので消されます。その結果、次のことが起きていました。

- 問題の前に読む説明（`teaching_text`）、導入の一文、図、数式、記述式の回答欄が、回答前の学習者に見えない。
- 採点後は問題文と選択肢が消え、何を間違えたのかを読み返せない。
- 誤答のあとに書かれた説明（`mastery_reteach`）が表示されない。
- 小練習の結果が英語で、次へ進む操作がなく、12 秒後に内部向けの指示が学習者の発言として自動で送られる。
- 説明の回答に、ツール名を含む指示文が付いて送られる。このため「不知道」も説明として扱われ、ADR 0029 の判定をすり抜ける。

## 決定

| 動作 | 担当するモジュール |
|---|---|
| 回答待ちの問題の内容（正解と解説は含めない） | `api/routers/mastery_path.py` の `_open_question_card`（形は `learning/question_card.py`） |
| カードをどのメッセージに置くか | `web/lib/mastery-question.ts` の `lastMessagePosing` と `openQuestionCard` |
| カードの表示 | `MasteryQuestionCard` だけ |
| 小練習の採点と正解 | `micro-drill/result` と `micro-drill/status`。正解は回答済みの項目だけ返す |
| 手順の名前 | `web/lib/trace-tools.ts` の `TOOL_VERBS` |

- ADR 0013 の「スナップショットが正」はそのまま残します。変えるのは表示する場所と形です。回答待ちのカードは、その問題を最後に出したメッセージの中に一度だけ、完全な形で表示します。会話の中に該当するメッセージがなければ、会話の末尾に表示します。
- 新しい問題に置き換えられた古いカードは、回答できない状態で残し、記録していないことを書きます。
- 採点後も、説明、問題文、選択肢を残します。
- 学習者の名前で送る文は、学習者が書いた言葉か、押したボタンと同じ意味の短い文だけにします。ツール名や内部向けの指示は付けません。自動では送りません。
- 手順の名前がないツールは英語名のまま表示されるため、すべてのツールに名前を付けます。

## 確認

- `tests/r11/test_mastery_open_card.py`：スナップショットに説明が入り、正解と解説が入らないこと。
- `upstream/DeepTutor/web/tests/mastery-question.test.ts`：カードを置くメッセージと、内容の優先順位。
- `upstream/DeepTutor/web/tests/mastery-question-card.spec.tsx`、`mastery-explain-card.spec.tsx`：採点後の表示、置き換え、誤答後の説明、小練習、送る文。
- `upstream/DeepTutor/web/tests/trace-tools.test.ts`：DeepTutor と Host が出すすべてのツールに中国語と英語の名前があること。新しいツールに名前を付け忘れると失敗します。
