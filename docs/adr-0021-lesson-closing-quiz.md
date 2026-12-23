# ADR 0021：授業の最後に小テストを置き、回答を学習記録に入れる

- 状態：承認済み
- 日付：2026-12-22
- 対象：`upstream/OpenMAIC/lib/deepsteam/lesson-check.ts`（最後の小テストの担当）、`deeptutor/learning/classroom_evidence.py`（回答を学習記録に変える担当）

## 背景

- 授業（OpenMAIC）の小テストは、授業の中で採点して表示するだけでした。
- 回答は学習記録に残らず、復習カードも作られず、習熟度にも反映されませんでした。
- 授業の最後に理解を確かめる問題があるかどうかは、モデルの出力次第でした。

## 決定

### 1. 授業は 3～5 問の小テストで終わる。学習者の希望が先に立つ

授業の構成（アウトライン）を作った直後に `ensureLessonCheck` を適用します。

```text
the learner refuses a quiz          -> no quiz in the lesson
number or kinds were asked for      -> keep them as planned, at most 20 questions
last outline is a quiz              -> keep it, 3..5 questions, at least one short answer
otherwise                           -> append "Lesson check" / 「课后小测」 covering the lesson's key points
```

学習者の希望は、構成を書くモデルが `closingQuiz`（`open`、`asked`、`refused`）として答えます。はじめは希望を見ずに 3～5 問に揃えていました。「不要小测」と頼んだ授業にも小テストが付き、二人目の読み手がその問題を消して、問題のないページだけが残りました。「10 道单选题」も 5 問になりました（2026-12-23）。

問題のない小テストは、授業に入れません。三回書いても使えない小テストは省き、ほかのページは残します。

記述式の問題には、採点の観点（採点ポイント）を一行ずつ配点付きで `commentPrompt` に書かせます。採点（`/api/quiz-grade`）は、ポイントごとに独立して点を与え、書かれていないポイントには点を与えません。

### 2. 授業の回答は一度だけ学習記録に入る

```text
quiz-view (browser)  graded -> outbox (localStorage) -> /api/deepsteam/quiz-evidence
OpenMAIC server      question + answer key from the saved classroom, choices re-graded
portal               /api/harness/internal/classroom-evidence (service token)
                     adds lesson title and the objective link it owns
DeepTutor            /api/question-notebook/classroom-assessments -> record_assessment
```

1. 問題文と正答は保存済みの授業から読み取ります。ブラウザーから受け取るのは回答と、記述式の得点・講評だけです。選択式はサーバーで採点し直します。
2. 回答は ADR 0019 の学習記録（`assessment_attempts`）に入ります。誤答と部分正解は問題帳に入り、復習カードになり、「今日」にも表示されます。
3. 記述式は得点の割合を証拠の品質にします。8 割以上は正解、0 より大きければ部分正解、0 は誤答です。
4. 試行 ID は `classroom:{attemptId}:{questionId}` です。同じ報告を何度送っても一度だけ数えます。授業で解き直した場合は新しい試行として同じカードに追加します。
5. ブラウザーは送れなかった報告を保持し、次に小テストを開いたときに送り直します。受け付けられない報告（4xx）は破棄します。
6. 授業を作るときに習熟度の学習目標を指定した場合（「今日」の「授業を作る」から開いた場合）、その授業の回答はその学習目標の証拠になります。結び付けを決めるのはポータルの授業の記録だけで、授業側からは指定できません。存在しない学習目標への結び付けは捨てます。

## 影響

- 取り決めのテスト：`upstream/OpenMAIC/tests/deepsteam-lesson-check.test.ts`、`tests/test_classroom_evidence_portal.py`、`deeptutor/learning/tests/test_classroom_evidence.py`、`web/tests/education-objective-link.spec.ts`。
- 既存の授業には最後の小テストが追加されません。新しく生成した授業から適用されます。
- 希望の読み取りは、`gpt-6-luna`（強さ low）で確かめました。断る、数を決める、種類を決める、何も言わない、の七通りの頼み方を 2 回ずつ試し、14 件とも合っていました。
- 実際のモデルによる記述式の採点の質は、この環境では確認していません。

## 採用しなかった案

- 小テストを授業の外（教材画面）で別に出す案：授業の中の小テストと二重になり、生成のためのモデル呼び出しも増えます。
- ブラウザーの採点結果をそのまま信用する案：選択式の正誤を書き換えられます。
- 授業ごとに学習目標をモデルに推測させる案：誤った学習目標に証拠を入れてしまいます。
