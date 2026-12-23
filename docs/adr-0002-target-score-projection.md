# ADR-0002：一律の基準ではなく目標得点からの見積もりを使う

- 状態：承認済み
- 日付：2026-11-22
- 対象：習熟度の学習計画

## 背景

習熟度の判定基準は、すべての学習目標に同じ要件を課していました。

```text
MEMORY / PROCEDURE -> mastery >= 0.9
CONCEPT / DESIGN   -> one qualitative pass
```

目標が 150 点中 100 点の学習者にも、72 個すべての学習目標を同じ深さまで習得することが求められていました。学習目標ごとの判定は正しかったものの、計画を立てる処理には「この試験目標に対して十分か」という考え方がありませんでした。

## 決定

学習目標の種類ごとの判定基準は変更しません。その代わりに、試験の得点見積もりを別に追加します。

```text
target_score
score_buffer
score_max = 150
exam_weights[kp]
required_depth[kp] = mastery | standard | awareness
predicted_score = weighted mastery average * score_max
stop_at = min(score_max, target_score + score_buffer)
target_reached = predicted_score >= stop_at
```

復習の計画では、`target_reached` に達した時点で必須の復習を追加するのをやめ、最近の誤答だけを残します。`awareness` の学習目標は、未解決の誤答がない限り、通常の復習予定の一覧から除外します。

## 影響

- 一つの学習目標を習得したかどうかは、引き続き判定基準が決めます。
- 一回の復習でどこまで進めれば十分かは、見積もりが決めます。
- `predicted_score` は較正された試験の予測ではありません。実際の得点予想として表示してはいけません。
- `target = 0` の場合は「67.6 / 0」ではなく、"maintenance only" と表示します。
- 2026-12-22 の追記：見積もりの点数は、画面のどこにも出しません（ADR 0068）。

## 採用しなかった案

- すべての判定基準を 0.6 に下げる案：すべての学習目標が中途半端な習得になります。
- 決まった数の学習目標を終えたら止める案：試験での配点と誤答を考慮していません。
- 較正せずに実際の試験得点を使う案：根拠のない精度を装うことになります。
