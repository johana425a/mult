# ADR 0019：学習記録と復習アルゴリズムを一つにまとめる

- 状態：承認済み
- 日付：2026-12-22
- 対象：`deeptutor/services/practice/storage.py`（問題単位の復習状態の担当）

## 背景

これまで、同じ誤答に二つの復習予定が付いていました。

- 習熟度学習で誤答すると、知識点（KP）の保持率モデル（`learning/scheduler.py`）が次回の復習日を決めます。
- 同じ誤答は問題帳にも保存され、トリガーが SM-2 方式の復習状態（`practice_review_state`）を作ります。こちらは 1 日後に出題します。
- 練習ページで「覚えた」と評価しても、KP の習熟度には反映されませんでした。
- 練習ページの「習得済み」は「3 日後にもう一度」という意味しかありませんでした。

## 決定

一つの学習記録と一つの復習アルゴリズムを使います。

```text
record    assessment_attempts   every graded answer, every surface (append-only)
algorithm SpacedRepetitionScheduler (stability / retrievability)
```

1. 練習ページの復習は、練習イベントと同じトランザクションで `assessment_attempts` に追加します（`source=practice_review`、`assessment_type=review`）。
2. 習熟度の KP に結び付いた問題は、自分の復習予定を持ちません。KP の復習日に出題され、その復習は KP の証拠になります。KP への反映はコミット後に行い、失敗した場合は起動時の照合処理（`reconcile_linked_assessments`）がやり直します。証拠 ID が同じなら二重に数えません。
3. KP に結び付いていない問題（取り込んだ問題、チャットで作った問題など）は、同じ `SpacedRepetitionScheduler` の状態を `retention_json` に保存します。
4. 結び付いていた KP や学習経路が削除された場合、その問題は自分の予定に戻ります。
5. 評価の対応は次のとおりです。

```text
again -> incorrect, quality 0.0
hard  -> partial,   quality 0.6
good  -> correct,   quality 0.85
easy  -> correct,   quality 1.0
```

6. 画面の「習得済み」という表示をやめ、「覚えている」と次回の復習日を表示します。習熟度は KP の画面だけが表します。

## 移行

- SM-2 の行（`interval_days`、`ease`、`streak`）は読み取り専用の旧列として残します。
- 旧行は次に復習したときに変換します。保存済みの復習日はそのまま使い、間隔を初期の安定度に換算します。
- 読み取り（一覧、件数、キュー）ではデータベースを書き換えません。
- KP に結び付いた問題の `due_at` は、表示と代替用に KP の復習日を写した値です。キューは常に KP から計算します。

## 影響

- 復習の予定を決めるのは `SpacedRepetitionScheduler` だけです。`services/practice/scheduler.py` には評価と日付の補助だけが残ります。
- 取り決めのテストは `deeptutor/learning/tests/test_unified_review.py` です。習熟度での誤答、練習ページでの復習、通信が切れた後の再送、SM-2 時代のデータ、削除された KP、コミット後の中断を扱います。

## 採用しなかった案

- SM-2 を残し、KP 側から同期する案：二つの状態が食い違い続けます。
- 問題ごとの予定を KP の予定で上書きする案：並行する状態が残り、どちらが正しいか分からなくなります。
- データベースを一括で書き換える案：読み取りで状態を変えないという取り決め（ADR 0012）に反し、途中で止まると回復が難しくなります。
