# DeepSteam

DeepSteam は、教材を読みながら質問し、対話や演習で理解を確かめられるデスクトップアプリです。文書の元のページや動画の字幕から学習を始め、必要な場面に戻って内容を確認できます。

**デスクトップ版のソースコード　2026年12月21日版**

公開番号 `2026.12.21-r11.6`　｜　[利用ガイド](GUIDE.md)　｜　[更新内容](RELEASE.md)　｜　[変更履歴](PROJECT-LOG.md)

このブランチでは、デスクトップ版に適用した修正を公開しています。GitHub からダウンロードできる ZIP にはソースコードが入っています。実行環境やインストーラーは含まれません。

## 学習の流れ

1. **教材を開く**　作業スペースに文書や動画を追加します。読書画面では参照元をたどり、動画では字幕の時刻から該当箇所に戻れます。
2. **質問して試す**　チャットで解説を求めたり、個別学習で問題に答えたりできます。教材に沿った授業の作成と、授業中の対話にも対応しています。
3. **結果を確かめる**　生成された文書をプレビューし、必要なファイルを保存します。会話の履歴、学習の要約、習熟度はそれぞれ別に記録されます。

## 今回の主な変更

- **会話の再開**　回答を再生成する際の履歴の範囲を修正し、接続が切れた後も実行中の処理や確認待ちの状態を追跡できるようにしました。
- **操作の許可**　作業フォルダー、コマンドの実行、デスクトップ操作の許可を区別します。別の作業スペースに切り替えた際に、元の処理への応答が混ざる問題にも対処しました。
- **バックグラウンド処理**　進行中の作業を確認し、必要に応じて中止できます。完了した処理の成果物を再取得する際の不具合も修正しました。
- **読書と動画**　教材一覧の更新、動画サービスへの再接続、字幕の取り込み、再生画面の更新を改善しました。

## 開発者向けの案内

| 知りたいこと | 参照先 |
| --- | --- |
| 実行環境の準備と制約 | [利用ガイド](GUIDE.md)・[ソースの由来](docs/source-provenance.md) |
| 画面と実行基盤の関係 | [設計の概要](docs/architecture.md)・[Harness の構成](integration/harness/README.md) |
| 会話を再生成する際の動作 | [履歴と復旧](docs/chat-control-followup.md)・[チャットと動画の修正](docs/harness-chat-repair.md) |
| テストの実行方法と確認範囲 | [回帰テスト](tests/r11/README.md)・[検証記録](docs/validation.md)・[公開前の確認項目](docs/release-gate.md) |
| 残っている課題 | [対応状況](docs/project-status.md)・[レビューの手引き](docs/review-guide.md) |

公開ファイルの整合性は、Python 3.12 以降でリポジトリのルートから確認できます。検査にモデル接続やアカウントは不要です。

```powershell
python scripts/verify_public_source.py
```

アプリは複数の表示言語に対応しています。モデルへの接続情報は利用する環境で設定してください。モデルの重み、認証情報、ブラウザーのセッション、個人の教材や学習記録は同梱していません。

## 構成とライセンス

`desktop/` にデスクトップ画面、`integration/` に実行基盤との連携、`portal/` に内部 API、`scripts/` に起動や更新の処理、`installer/` に配布用のソースがあります。上流プロジェクトのソースは `upstream/` に収録しています。

DeepSteam は [DeepTutor](https://github.com/HKUDS/DeepTutor)、[OpenMAIC](https://github.com/THU-MAIC/OpenMAIC)、[DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) を利用しています。任意のローカル文書解析では [MinerU](https://github.com/opendatalab/MinerU) と [llama.cpp](https://github.com/ggml-org/llama.cpp) を利用します。

再配布の際は、各プロジェクトのライセンス、[権利表示](licenses/NOTICE.md)、[変更箇所の記録](licenses/MODIFICATIONS.md) をご確認ください。[MinerU のライセンス](licenses/mineru/MinerU-LICENSE.md) には権利表示や商用利用に関する追加条件があります。各プロジェクトの権利はそれぞれの権利者に帰属します。

開発と使用例の作成にはコーディング支援ツールを使用しました。
