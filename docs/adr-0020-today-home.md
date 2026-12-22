# ADR 0020：最初の画面を「今日」にする

- 状態：承認済み
- 日付：2026-12-22
- 対象：`deeptutor/learning/today.py`（今日やることの担当）、`web/components/learning/TodayHome.tsx`（表示）

## 背景

- アプリはチャット画面（`/chat`）から始まっていました。
- 期限を迎えた復習は、習熟度のページと練習ページに分かれて表示されていました。
- 次に学ぶ知識点と、最近間違えた問題をまとめて見る場所がありませんでした。

## 決定

最初の画面を `/today` にします。表示する内容は三つで、どれも ADR 0019 の一つの学習記録から読み取ります。

```text
reviews         due objectives (with their saved wrong questions) + due unlinked questions
learn_next      each active path's next objective (next_objective(include_reviews=False))
recent_mistakes latest answer wrong or partial, within 48 hours, any surface
```

1. `GET /api/dashboard/today?timezone=...` が、すべてのワークスペースの内容をまとめて返します。読み込めないワークスペースは `unavailable_workspaces` に入れ、ほかの内容は表示します。
2. この API は読み取り専用です。データベースを書き換えません。
3. 復習は忘れやすい順（忘却リスクが高く、期限を長く過ぎているもの）に並べます。知識点に結び付いた誤答は、その知識点の行に件数として表示し、二重には並べません。
4. 画面の操作は既存の入り口だけを使います。復習は `startMasteryReview`、学習は `startMasteryStudy`、問題の練習は `PracticeSession` です。
5. デスクトップアプリは、日付が変わって最初に起動したときは `/today` を開きます。同じ日のうちは前回のページを開きます（`desktop-preferences.cjs` の `last_route_at`）。ブラウザーで `/` を開いた場合も `/today` に移動します。
6. 左のメニューの先頭に「今日」を追加します。

## 影響

- 取り決めのテストは `deeptutor/learning/tests/test_today.py`、`web/tests/today-home.spec.tsx`、`desktop/startup-copy.test.cjs`、`desktop/startup.test.cjs` です。
- 以前のバージョンで保存された「前回のページ」には日時がないため、更新後の最初の起動では `/today` を開きます。

## 採用しなかった案

- 学習ハブ（`/learning`）を最初の画面にする案：入り口の一覧であり、今日やることを示しません。
- 常に前回のページを開く案：新しい日に期限を迎えた復習が見えません。
- 画面ごとに個別の API を呼ぶ案：同じ問題が二か所に表示され、件数が食い違います。
