# ADR 0045 モデルが書いたままの図を描く

## 背景

図は、チャットの Mermaid、「可視化」、本の図と操作できる図の三か所に出ます。モデルがよく書く形を集めて、実際の描画に渡しました。

1. **普通のラベルで Mermaid が描けない。** `A[酶(E)]`、`B[Km = 5 μmol/L (37°C)]`、`end` という名前の点、全角の矢印や括弧で、「構文エラー」の図になりました。中国語の理系の図では、括弧のない図のほうが珍しいです。
2. **図の代わりに、道具の使い方の誤りが出る。** モデルが図を答えの本文に書くと、図は捨てられ、「可視化の道具が呼ばれなかった」という誤りで終わりました。
3. **少しの違いで図が捨てられる。** `chart.js` という名前、JSON ではなく JavaScript で書いた設定、説明文の付いた SVG、「リセット」という言葉のないページは、受け取られませんでした。
4. **本の図は一度の失敗で終わる。** 直す手順は「可視化」にだけありました。
5. **操作できる図が、外のサイトにつながらないと空になる。** 数式も Chart.js も d3 も公開 CDN から読んでいました。つながらない場所では、数式は `$…$` のまま、図は何も言わずに空でした。
6. **ラベルの文字が欠け、数式が記号のまま出る。** Mermaid は「[S]<Km 时，v 与 [S] 成正比」の `<K` をタグの始まりと読み、図には「[S]」だけが残りました。誤りは出ません。`$K_m$` や `$V_{max}$` は、Mermaid、SVG、Chart.js のどれでも記号のまま出ました。
7. **「CO₂」や「复合体Ⅱ」という名前の点があると、図全体が描けない。** 本の章の図は、章の題名を点の名前にしていました。そういう章のある本では、最初のページの図が出ませんでした。

## 決定

| 動作 | 担当するモジュール |
|---|---|
| Mermaid の書き直し | `web/lib/mermaid-repair.ts`、`web/components/Mermaid.tsx` |
| 図のラベルの数式を、普通の文字で書く | `web/lib/formula-text.ts` |
| 本の章の図 | `web/lib/concept-graph.ts`、`deeptutor/book/blocks/concept_graph.py` |
| 返答から図を取り出し、形をそろえる | `deeptutor/agents/visualize/settling.py`（`settled`） |
| 描く、確かめる、一度直す | `deeptutor/agents/visualize/pipeline.py`（`draw`） |
| 可視化の一回の会話の終わり方 | `deeptutor/visualizers/loop_capability.py`、`deeptutor/visualizers/tool.py` |
| 図が使うライブラリ | `web/scripts/copy-figure-assets.mjs`、`web/lib/figure-kit.ts`、`web/lib/iframe-html.ts` |
| 図だけの答えに付く注記 | `integration/harness_turn.py` |

- Mermaid は、先に書かれたままで描きます。描けないときだけ書き直して、もう一度描きます。描ける図は、文字が欠けるときのほかは変えません。書き直すのは、引用符のないラベル、予約された名前、矢印、注釈、色の指定などの書き方だけで、点と線は足しません。
- 文字が欠けるのは、ラベルの中の不等号と、矢印の上の `<sup>` と `<sub>` です。この二つは、描く前に直します。
- 図のラベルは数式を組めません。`$K_m$` は「Km」、`$\Delta G^{\circ\prime}$` は「ΔG°′」、分数は「Vmax[S]/(Km + [S])」のように、人が手で書く形にします。Mermaid、SVG、Chart.js に共通です。「$5 和 $10」のような金額は変えません。
- 章の図の点は、題名ではなく番号で呼びます。題名はラベルにだけ出ます。前に作った本でも同じです。
- 図は、道具で渡しても、答えの本文に書いても受け取ります。どちらでもないときは、理由を伝えて一度だけ頼み直します。
- 直せる違いは直して受け取ります。JavaScript で書いた設定は、値だけを読み、関数は除きます。コードは実行しません。途中で切れた返答は、受け取りません。
- 安全の検査は変えません。スクリプトや外部の読み込みを含む SVG は、これまでどおり断ります。
- 図が得られないときは、モデルの説明を残し、描けなかったことと次にできることを一文で伝えて終わります。会話は失敗になりません。モデルが何も返さなかったときは、これまでどおり「もう一度」が出ます。
- 本の図と操作できる図も、同じ手順で描き、一度だけ直します。
- KaTeX、Chart.js 4、d3 7、three.js 0.160 は、アプリに入っているものを使います。モデルが CDN の住所を書いても、同じ版ならアプリのものに置き換えます。ほかの版とほかのライブラリは、書かれた住所のままです。図は発信元のない枠で動くので、数式の字体は CSS の中に入れます。
- three.js は小さな版ごとに使い方が変わるので、0.160 だけを置き換えます。追加の部品は、図でよく使う 41 個を同梱します（`web/lib/three-addons.json`）。住所は import map にフォルダーで書かれるため、同梱した部品にだけ、フォルダーより優先される個別の行を足します。同梱していない部品は CDN から読みますが、同じ three.js につながります。使う版と import map は、モデルへの指示にも書きます。発信元のない枠からモジュールを読むには許可のヘッダーが必要なので、`/figure-kit/` だけに付けます（`web/next.config.js`）。
- デスクトップ版の外枠は、発信元のない枠からの読み込みを断ります。`/figure-kit/` のスクリプトと CSS だけを例外にしました（`desktop/transport.cjs`）。これがなかった間は、どの操作できる図にも「部品をダウンロードできない」という注意が出て、Chart.js と d3 の図は空でした。
- 授業の操作できるページと 3D のページも、同じファイル（化学式の mhchem を含む）を使います（`upstream/OpenMAIC/lib/utils/app-libraries.ts`）。保存済みの授業と、授業の書き出しにも効きます。CDN につながらない場所で、動いているページに「このインタラクティブは実行できませんでした」と出ることはなくなりました。ブラウザーで開いた授業は、これまでどおり CDN から読みます。
- 操作できる図の「新しいタブで開く」は、タブのないデスクトップ版では何も起きませんでした。その場で全画面にします。枠ごと広げるので、途中まで進めた練習は残ります。
- ほかの部品を読み込めなかったときは、図の下にそう書き、「もう一度」を出します。
- 道具を使えないモデルでも、図を本文に書く方法で「可視化」が使えます。

## 制限

- Mermaid では、`A[a]:文字`、`A[a](b)`、括弧を含むクラス名の三つの形が、まだ描けません。その場合は、これまでどおり、元の文が出ます。
- 地図のデータと、ほかのライブラリを使う図は、ネットワークが必要です。授業のプログラミングのページ（Pyodide、Babel）も同じです。
- 図の内容が正しいかどうかは、確かめません。
- 本物のモデルが作った図は、Linux のデスクトップ版で 2 つ確かめました。`gpt-6-luna` の操作できるミカエリス・メンテン式の図と、`deepseek-flash` が作った授業の三次元のヘモグロビンです。三次元のページは、外のサイトにつながらない状態で、アプリに入っている three.js 0.160 と OrbitControls で描けました。Windows にインストールしたアプリでは確認していません。

## 確認

`tests/test_visualization_payloads.py`、`tests/test_harness_turn_journeys.py`、`tests/test_book_generation.py`、`upstream/DeepTutor/web/tests/mermaid-repair.spec.tsx`、`upstream/DeepTutor/web/tests/formula-text.test.ts`、`upstream/DeepTutor/web/tests/concept-graph.test.ts`、`upstream/DeepTutor/web/tests/visualize/VisualizationViewer.spec.tsx`、`upstream/DeepTutor/web/tests/figure-kit.test.ts`、`upstream/DeepTutor/web/tests/figure-missing-library.spec.tsx`、`upstream/OpenMAIC/tests/deepsteam-lesson-libraries-offline.test.ts`、`desktop/transport.test.cjs`
