# ADR 0081 設定と授業の「次の一歩」をその場に置く

## 背景

学習者と同じ順序で設定と授業の画面を操作し、失敗はしないのに使いにくい箇所を調べました（ADR 0080 の続き）。

- 最初に開く「今天」は、モデルの接続が先に必要なことを伝えませんでした。
- DeepSeek 以外のモデルを使うには、二つの設定ページで約 14 回の操作が必要でした。通義、智譜などの中国語名では提供元が見つからず、`http://` のないアドレスでは「続ける」が理由なく押せませんでした。接続を試しただけで「未保存の変更」と表示されました。
- 記憶、能力、ワークスペースの設定は、chunk、L2 / L3、max_tokens など開発者の言葉で書かれていました。チャットと解題の数値は、デスクトップ版では共通エンジンが決めるため、変えても何も起きませんでした。
- Claude Code のモデル一覧は、古い版の番号（Opus 4.8 など）を表示しました。
- 既定のモデルを変えても、モデル設定ページの先頭は前のモデル名のままでした。
- 授業の「ワークスペースから選ぶ」は、ボタンから離れたページ上部に開き、別のタブに移っても閉じず、次に押せるものがありませんでした。
- 資料を選んでいない学習目標でも、最初の発言は「選んだ資料を使って」でした。初めて間違えた項目にも「学習中に戻りました」と表示されました。

## 決定

| 動作 | 担当するモジュール |
|---|---|
| 使用中のモデルの読み取り | `hooks/useModelConnection.ts`（サイドバー、設定、「今天」が同じ値を使う） |
| モデルが未選択かどうか | `lib/model-connection.ts` の `needsModel` |
| 試験、保存、既定への設定を一度に行う | `features/settings/store/SettingsStore.tsx` の `startUsingModel`（画面は `StartWithModel.tsx`） |
| 接続先アドレスの補完 | `lib/provider-address.ts` |
| 提供元の検索語 | `lib/provider-search.ts`（設定画面だけが読み込む） |
| 未保存かどうかの比較 | `lib/model-settings.ts` の `editedCatalog`（試験の結果は編集に数えない） |
| 普段は変えない値の置き場所 | `components/settings/shared.tsx` の `AdvancedSettings`。設定の目次では「高级」の組 |
| 授業の資料選択をどこに開くか | `components/education/EducationStudio.tsx` の `SourcePicker` |
| 習得済みの項目が学習中に戻ったか | `deeptutor/learning/policy.py` の `is_back_in_learning` |
| 学習目標に資料があるか | `lib/mastery-mode.ts` の `hasChosenMaterials` |

守る規則は次のとおりです。

- 試験に通ったモデルだけを保存します。通らなければ設定は変わりません。
- 効果のない値は表示しません。デスクトップ版のチャットと解題は共通エンジンで動くため、チャットの数値と、解題の温度、長さ、手順数を表示しません。学習の会話も、ADR 0070 の変更で同じエンジンに移ります。
- 別名（opus、sonnet、haiku、fable）は、導入済みの Claude Code が知る最新のモデルを指します。版の番号は一覧に書きません。
- 学習サービスの起動中は、モデルが未選択だと判断しません。
- ワークスペースを選ぶと授業の画面全体が入れ替わります。入力済みの題名と目標は、メモリーだけで引き継ぎ、保存しません。
- 自動保存の設定（表示言語、外観）はその画面に書きます。ほかの設定は下の「应用更改」で反映します。

授業のページ下部にあった「备用工作台」は、同じ画面に戻るだけのリンクだったため削除しました。設定の保存形式と API は変えていません。以前に保存した値もそのまま残ります。

ネットワークの設定は変更していません。デスクトップ版はすでに簡単な画面で、開発者向けの項目は Web 版にだけ表示されます。

## 確認

- `web/tests/connect-another-model.spec.tsx`、`web/tests/model-setup-status.spec.tsx`、`web/tests/today-home.spec.tsx`
- `web/tests/plain-settings.spec.tsx`、`tests/test_connect_another_model.py`
- `web/tests/classroom-source-picker.spec.tsx`
- `web/tests/mastery-opening-message.test.ts`、`web/tests/mastery-explain-card.spec.tsx`、`tests/r11/test_mastery_back_in_learning.py`
