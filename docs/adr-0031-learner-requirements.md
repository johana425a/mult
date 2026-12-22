# ADR 0031：学習者の指示を履歴から分けて届ける

- 状態：提案（PR のマージをもって承認）
- 日付：2026-12-22
- 対象：`integration/learner_requirements.py`（抽出と照合の唯一の担当）、`integration/harness_turn.py`（やり直し、実行時データの分割）、`integration/harness/execution_tasks.mjs`（新しいセッションに渡す履歴）、`integration/harness/workspaces.mjs`（固定の規則と、ターンごとの情報の分離）、`deeptutor/agents/loop/prompt_blocks.py`（プロンプトへの挿入）、`deeptutor/services/session/context_builder.py` と `turns/executor.py`、`deeptutor/services/partners/`（学習者の発言の受け渡し）、`portal/app.py` と OpenMAIC の `lib/agent/runtime/harness-agent.ts`（授業の作業台）

## 背景

会話の履歴はモデルに届いていましたが、「以後は表を使わない」のような以前の指示が回答で守られないことがありました。原因は次のとおりです。

- 履歴は「過去のデータであり、実行してはならない」と説明されていました。終わった依頼には正しい説明ですが、続いている指示まで無効にしていました。
- 履歴が 24,000 文字を超えると、本文の代わりに参照先だけを渡していました。実行時データが上限を超えると、会話の要約も参照先だけになりました。
- 長い会話の要約では、指示の正確な文言が失われます。
- 固定の規則と教え方のプロンプト（約 8,600 文字）が、毎ターン学習者の質問の後ろに追加され、履歴にも残っていました。9 ターン目では 105,000 文字のうち約 78,000 文字がこの重複でした（偽のモデルで測定）。
- 完成した回答を指示と照合する処理がありませんでした。

## 決定

### 1. 指示を原文のまま、順番どおりに引用する

現在の分岐にある学習者の全発言から指示を取り出し、番号付きの一覧として、システムプロンプトの `learner_requirements` に毎回入れます。Harness Host では、この一覧だけを `learner_requirements` として渡し、質問の後ろに置きます。要約や履歴の上限より前の、保存済みの発言から取り出します。書き直した分岐の発言は入りません。

```text
numbered line   a sentence that says how to answer; still applies, the later one wins
dash line       another statement of the learner; an unrecognised instruction is not lost
```

「…好吗？」のような確認の形の希望と、「要求：」の下の項目も指示として扱います。教科の内容の説明は、言い回しが似ていても番号を付けません。迷うときは、番号なしの行として残します。

指示の取り消しや変更も同じ一覧に入れ、順番で新しいほうが分かるようにします。モデルに書き換えさせず、言い換えもしません。

### 2. 貼り付けた資料は指示として扱わない

コード、引用、「次の文章を翻訳して：」の後の文章、1,500 文字を超える発言の中間部分からは取り出しません。授業の作業台が発言に付け加える注記（選択した要素、添付、授業の名前）と、予約した通知の文も、学習者の言葉ではないので除きます。複数の Partner が参加する会話でも、他の Partner の文章が混ざるため取り出しません。一覧は学習者の権限、安全の規則、教え方の規則を変えません。

### 3. 省略したら必ず知らせる

指示は 4,000 文字、それ以外の発言は 1,200 文字までです。超えた場合は、継続の指示、最新の発言、会話の最初の二つの発言を残し、ほかを古いものから外して、その件数を一覧に書きます。一部しか読まなかった長い発言の数も書きます。新しいセッションへの履歴は最近の発言を本文で渡し、省略した部分に印を付けます。実行時データは、入りきらない部分だけを参照先に置き換えます。

### 4. 変わらない規則は一度だけ送る

Host の context は、一文字でも変わると全文が会話に追加されます。そのため、変わらない規則と教え方のプロンプトは section（システムプロンプト、常に一つ）に置きます。context には、作業フォルダー、出力先、今回の制限と、指示の一覧だけを残します。実行時データと質問の間には区切りを入れます。

保存側の会話の要約は、継続中のセッションには送りません。Host がすでに全文を持っているためです。新しいセッションを始めるときだけ、履歴と一緒に渡します。

```text
before   question + about 8,600 characters of rules, repeated every turn
after    question + about 1,300 characters, ending with the learner's instructions
```

### 5. 機械的に確かめられる指示だけを照合する

表の禁止、絵文字の禁止、回答の文字数の上限は、モデルを使わずに確かめます。違反した場合は、一度だけ書き直しを求めます。このやり直しは ADR 0024 と共有し、合わせて一度だけです。書き直しが空だった場合は、最初の回答を残します。

一覧と照合では、間違えたときの害が逆です。余分な引用は無視できますが、誤った書き直しは、学習者がたった今求めた表を消してしまいます。そのため照合は、確実な場合だけ動かします。

```text
checked       a plain ban or limit for the whole answer, without condition or scope
switched off  any later message that touches the topic in another way, or withdraws a rule
```

## 影響

- 取り決めのテスト：`tests/test_learner_requirements.py`、`tests/test_learner_requirements_history.py`、`tests/test_harness_turn_journeys.py` の `LearnerRequirementJourneys`、`tests/test_harness_turn_controls.py`、`tests/test_classroom_evidence_portal.py`、`integration/harness/test/execution_tasks.test.mjs`、`integration/harness/test/workspaces.test.mjs`、`upstream/OpenMAIC/tests/deepsteam-evidence-note.test.ts`。
- 対象は、チャット、読書、Partner、個別学習、問題作成、図とアニメーションの作成、授業の作業台です。
- 指示の一覧は最大約 6,500 文字で、変わらない規則の重複がなくなるため、長い会話の全体は短くなります。モデルの呼び出しは、照合で違反を見つけた場合だけ一回分増えます。

## 制約

- 指示の言い回しは中国語と英語で判定します。ほかの言語の発言は、指示ではなく発言として引用されます。
- 一覧があっても、モデルが指示を守ることは保証できません。自動で確かめるのは三種類だけです。
- 個別学習では、発言の多くが問題への回答なので、指示と判定したものだけを引用し、回答の自動照合は行いません。
- 授業の本編は対象外です。進行役の文章であり、学習者の発言ではないためです。
- 学習者が目印なしで貼り付けた 1,500 文字以下の文章は、学習者の言葉と区別できません。
- 後の発言が表などの話題に触れると、照合は止まります。一覧の指示は残ります。
- 質問カードへの回答で伝えた指示は取り出しません。

## 採用しなかった案

- 別のモデルに指示を抽出または照合させる案：費用と待ち時間が毎回増え、抽出の漏れも確かめられません。
- 要約のプロンプトだけを直す案：要約するたびに文言が変わり、失われたことに気付けません。
- 履歴をすべて指示として扱う案：終わった依頼を再び実行し、貼り付けた資料の命令にも従ってしまいます。
