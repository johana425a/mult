# DeepSteam

DeepSteam は、教材を読みながら質問し、対話や演習で理解を確かめられるデスクトップアプリです。文書の元のページや動画の字幕から学習を始め、必要な場面に戻って内容を確認できます。

**Windows 版（プレリリース）とソースコード　2026年12月22日更新**

公開番号 `2026.12.21-r11.7`　｜　[利用ガイド](GUIDE.md)　｜　[更新内容](RELEASE.md)　｜　[変更履歴](PROJECT-LOG.md)

## 入手方法

| 版 | 内容 | 入手先 |
| --- | --- | --- |
| r11.7（プレリリース） | Windows 10/11 の 64 ビット版インストーラー（約 1.2 GB、コード署名なし） | [r11.7 のリリース](https://github.com/johana425a/mult/releases/tag/r11.7) |
| r11.6.8（安定版） | 三つに分割したインストーラーと結合用スクリプト | [r11.6.8 のリリース](https://github.com/johana425a/mult/releases/tag/r11.6.8-settings) |
| `main` | 開発中のソースコード。r11.7 のインストーラーに入っていない機能を含みます | このリポジトリ |

「Code」からダウンロードできる ZIP はソースコードだけで、実行環境とインストーラーは入っていません。r11.7 は旧版と別のフォルダーに入り、旧版の学習記録は自動では移りません（`main` には引き継ぎの機能を追加済み）。

## 学習の流れ

1. **今日やることを見る**　最初の画面「今日」に、期限を迎えた復習、次に学ぶ内容、最近の誤答が並びます。（`main` のみ）
2. **教材を開く**　作業スペースに文書や動画を追加します。読書画面では参照元をたどり、動画では字幕の時刻から該当箇所に戻れます。
3. **質問して試す**　チャットで解説を求めたり、個別学習で問題に答えたりできます。教材に沿った授業の作成と、授業中の対話にも対応しています。
4. **結果を確かめる**　新しく作る授業は 3～5 問の小テストで終わり、その回答は学習記録に入ります（`main` のみ）。生成された文書をプレビューし、必要なファイルを保存します。会話の履歴、学習の要約、習熟度はそれぞれ別に記録されます。

## r11.7 の主な変更

- **会話が途切れない**　モデル側の一時的な失敗は自動で再試行し、答えられないときも途中までの回答を残して再開できます。
- **承認の徹底**　コマンド、拡張機能、MCP、修復の実行は、本人がアプリの画面で承認したときだけ進みます。
- **起動の改善**　起動に失敗したときは原因と対処を示します。モデルが使える状態なら接続画面を省きます。
- **インストーラー**　リポジトリのソースだけから GitHub Actions でビルドします。旧版は上書きしません。

## r11.7 の公開後に `main` へ入った変更

次の版で配布する予定の変更です。詳細は[更新内容](RELEASE.md#main-after-r11-7)をご覧ください。

- 旧版の学習記録を、新版の初回起動時に引き継ぐ機能
- 最初の画面「今日」と、一つにまとめた復習の予定
- 授業の最後の小テストと、学習記録への反映
- インストーラー、アンインストーラー、起動画面の 12 言語表示
- 画面ごとの読み込み量の削減と、授業の音声と再生の中止処理の修正
- コード署名の仕組み（証明書は未取得）と、Windows での Python テストの自動実行

## 開発者向けの案内

| 知りたいこと | 参照先 |
| --- | --- |
| 実行環境の準備と制約 | [利用ガイド](GUIDE.md)・[ソースの由来](docs/source-provenance.md) |
| 画面と実行基盤の関係 | [設計の概要](docs/architecture.md)・[Harness の構成](integration/harness/README.md) |
| 会話を再生成する際の動作 | [履歴と復旧](docs/chat-control-followup.md)・[チャットと動画の修正](docs/harness-chat-repair.md) |
| テストの実行方法と確認範囲 | [回帰テスト](tests/r11/README.md)・[検証記録](docs/validation.md)・[公開前の確認項目](docs/release-gate.md) |
| 設計上の決定 | [決定記録の一覧](docs/architecture.md#decision-records) |
| インストーラーの作成と署名 | [リリースの手順](docs/release-workflow.md)・[コード署名](docs/code-signing.md) |
| 残っている課題 | [対応状況](docs/project-status.md)・[レビューの手引き](docs/review-guide.md) |

公開ファイルの整合性は、Python 3.12 以降でリポジトリのルートから確認できます。検査にモデル接続やアカウントは不要です。

```powershell
python scripts/verify_public_source.py
```

学習画面は英語と中国語、授業の画面は 12 言語に対応しています。モデルへの接続情報は利用する環境で設定してください。モデルの重み、認証情報、ブラウザーのセッション、個人の教材や学習記録は同梱していません。

## 構成とライセンス

`desktop/` にデスクトップ画面、`integration/` に実行基盤との連携、`portal/` に内部 API、`scripts/` に起動や更新の処理、`installer/` に配布用のソースがあります。上流プロジェクトのソースは `upstream/` に収録しています。

DeepSteam は [DeepTutor](https://github.com/HKUDS/DeepTutor)、[OpenMAIC](https://github.com/THU-MAIC/OpenMAIC)、[DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) を利用しています。任意のローカル文書解析では [MinerU](https://github.com/opendatalab/MinerU) と [llama.cpp](https://github.com/ggml-org/llama.cpp) を利用します。

再配布の際は、各プロジェクトのライセンス、[権利表示](licenses/NOTICE.md)、[変更箇所の記録](licenses/MODIFICATIONS.md) をご確認ください。[MinerU のライセンス](licenses/mineru/MinerU-LICENSE.md) には権利表示や商用利用に関する追加条件があります。各プロジェクトの権利はそれぞれの権利者に帰属します。

開発と使用例の作成にはコーディング支援ツールを使用しました。
