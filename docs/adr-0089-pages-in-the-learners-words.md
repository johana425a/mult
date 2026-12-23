# ADR 0089 記憶のページと小さな表示を学習者の言葉にする

## 背景

合併後のアプリを、もう一度最初から学習者として操作しました（ADR 0080、0081 の続き）。

- 記憶のページは L1、L2、L3、surface、chunk、entry id など、内部の言葉で書かれていました。更新中の画面は処理の記録をそのまま並べ、結局何が変わったのかが分かりませんでした。
- 記憶の編集で保存に失敗しても「保存済み」と表示しました。保存せずに別のページへ移ると、書いた内容が黙って消えました。
- 提供元を追加する画面では、接続テストが七つの種類の下にあり、気づきにくい位置でした。
- 技能と MCP のページでは、題名より先に注意書きが出ました。小さい窓の工作区助手では、フォルダーの一覧が会話を画面の外へ押し出しました。
- 下書きの日時は「9h 前」、抜粋には `**` がそのまま出ました。内蔵の人格と技能の分類は `peer`、`office` など英語の識別名でした。
- モデルの文脈の長さが分からないとき、「提供されていない」と毎回表示しました。
- 記憶の出典の一覧は、すべて同じ「聊天里的记录」でした。学習記録の抜粋には「User query」など、モデル向けの見出しが混ざりました。
- 動画学習の設定は、YouTube を使う人にも Invidious サーバーの入力欄を表示しました。

## 決定

| 動作 | 担当するモジュール |
|---|---|
| 記憶の三つの層の名前、順序、説明 | `components/memory/memory-layers.tsx` |
| 更新中の出来事を文にする | `components/memory/memory-run-lines.ts` の `describeRun` |
| 学習記録の題名と抜粋の見せ方 | `components/memory/memory-records.ts` |
| 記憶のページの配置（容器の幅で決める） | `components/memory/MemoryPages.module.css` |
| 内蔵の人格と技能の分類の表示名 | `lib/builtin-descriptions.ts` の `shownPersonaName`、`shownSkillTag` |
| 学習目標の題名の下の一行 | `components/space/learning/format.ts` の `topicGoalLine` |
| 技能と MCP のページの注意書き | `components/space/ResourceLibraryNote.tsx`（題名の下に置く） |

守る規則は次のとおりです。

- 表示名は画面だけのものです。モデルと保存先には、これまでどおり識別名（`peer`、`L2` など）を渡します。学習者が付けた名前は、そのまま表示します。
- 「保存済み」は、サーバーが保存を受け付けたあとにだけ表示します。保存していない変更があるときは、離れる前に尋ねます。
- 更新中は編集できず、編集中は更新できません。同じ文書を二か所から書き換えないためです。
- 分からない値は表示しません。「不明」と書いても、学習者には選ぶ材料になりません。
- 出典には、もとの記録の題名を書きます。題名がまだ分からないときだけ、場所の名前を書きます。
- Invidious の入力欄は、それを選んだとき、またはアドレスが入っているときに表示します。
- 工作区助手が一列になる幅では、フォルダーを選んだあと、会話を先に置きます。

保存形式と API は変えていません。

## 確認

- `web/tests/memory-in-plain-words.spec.tsx`
- `web/tests/said-the-way-a-learner-reads-it.spec.tsx`、`tests/test_builtin_descriptions.py`
- `web/tests/connect-another-model.spec.tsx`
