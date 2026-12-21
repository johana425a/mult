# ADR 0010：習熟までの学習の流れを一つの明示的な状態機械で扱う

- 状態：承認済み
- 日付：2026-11-24
- 対象：習熟度の学習、復習、誤答の補習、ポイント別の補習、言い換え、章末テスト

## 背景

習熟度学習で想定する操作の順序を示します。

```text
ホーム → 個別学習 → 期限を迎えた復習または学習目標を選択
→ 復習 → 学習
→ 解説 → 選択問題を一問出題 → 採点
→ 誤答時はすぐに解説 → ポイントごとの補習 → 再練習
→ 言い換え問題
→ 小章末の記述問題
→ 進捗画面で習熟度、次回の復習、現在の段階を確認
→ 小章を完了
```

同じ状態を複数の管理元が書き込んでいたことが、不具合の再発を繰り返し招いていました。`loop.py` はツールの実行前に解説を要求済みとして記録していました。その後、復習モードでの拒否によって学習モードでの再試行が妨げられ、ターンが `CAPABILITY_FINISH_REJECTED` で失敗しました。構造化されたフィードバックと旧来の補習用プロンプトの間や、診断用の URL、チャットのルート、セッションの保存領域の間にも、同様の重複がありました。

## 決定

学習の流れを一つの明示的な状態機械で扱います。各状態の保存または導出は、ちょうど一つの管理元が行います。カードを提示済みとして記録するのは、そのツールが成功した後だけです。

### 状態

| 状態 | 意味 | 管理元 |
| --- | --- | --- |
| `review_due` | 復習期限が来た知識ポイントが再テストを待っています | `mastery_status.next` |
| `study_explain` | 採点の前に新しい内容を解説する必要があります | `MasteryExplainTool` |
| `study_quiz` | 選択問題が一つ出題中です | `MasteryQuizTool` + `PendingQuestion` |
| `wrong_reteach` | 直前の回答が誤答でした。再挑戦の前に解説します | `MasteryReteachTool` |
| `micro_drill` | 誤答ポイントのキューを順に解消しています | `MasteryMicroDrillTool` / `MasteryMicroDrillResultTool` |
| `study_restate` | 学習者がポイントを自分の言葉で言い換えます | `MasteryExplainTool` (`kind=restate`) + `MasteryAssessTool` |
| `chapter_test` | 章の終わりに行う記述式の正式なテストです | `MasteryExplainTool` (`kind=chapter_test`) + `MasteryAssessTool` |
| `mastered` | 基準を満たしました。次の復習を予定します | `MasteryGradeTool` / `MasteryAssessTool` |

### 遷移

```text
review_due --quiz correct--> mastered
review_due --quiz wrong----> wrong_reteach
study_explain --card posted--> study_quiz
study_quiz --correct--------> study_restate
study_quiz --wrong----------> wrong_reteach
wrong_reteach --card posted-> micro_drill
micro_drill --covered N/N---> study_quiz (retry)
study_quiz --correct--------> study_restate
study_restate --pass--------> mastered
study_restate --fail--------> study_explain
chapter_test --pass----------> chapter_done
chapter_test --fail----------> study_explain (named point)
mastered --------------------> next due date
```

### 制約

```text
1. No grading before a teaching card in study. A refused teaching call must not
   set any "posted" flag.
2. Any wrong answer enters wrong_reteach before another quiz.
3. A card tool may set explain_requested / quiz_requested only after success.
4. One card per turn. Duplicate explain calls replay the posted payload.
5. Micro drill submission must carry point_id; covered points are skipped.
6. Chapter test is long-answer with an explicit rubric; no fill-in-the-blank.
```

### 管理元の対応表

```text
mode            capabilities/mastery/binding.py + mastery_mode
explain state   MasteryExplainTool (loop.py only assembles kwargs)
quiz state      MasteryQuizTool + PendingQuestion
grade           MasteryGradeTool
reteach         MasteryReteachTool
micro           MasteryMicroDrillTool / MasteryMicroDrillResultTool
restate         MasteryExplainTool kind=restate + MasteryAssessTool
chapter test    MasteryExplainTool kind=chapter_test + MasteryAssessTool
finish guard    capabilities/mastery/loop.py (reads state, never invents it)
board           learning dashboard reads path state; no write path
```

## 影響

- 拒否された呼び出しが提示していないカードを、終了時の検査が要求することはなくなります。
- 復習から学習に移った後の再試行を認めます。
- 同じカードを繰り返し呼び出しても結果は変わらず、同じ内容を返します。
- 学習状況の画面は習熟度の情報を別に持たず、学習経路の状態を表示します。
- 回帰テストでは、カード一枚ではなく学習の流れ全体をたどる必要があります。

## 採用しなかった案

- 事前に記録する呼び出しを残し、拒否のたびに個別の対応を加える案：フラグの関係が増え続け、次のモードを追加すると別の漏れが生じます。
- 次の状態をモデルに文章で決めさせる案：検証できず、同じ呼び出しで同じ結果になる保証もありません。
- 習熟度の数値を学習状況の画面用に別の保存領域に置く案：二つの情報が次第に食い違います。
