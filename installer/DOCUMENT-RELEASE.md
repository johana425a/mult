# 文書処理に対応した Windows 版の配布記録

**この文書に記載した実行ファイルのビルドと配布の手順は廃止されています。** 現在の候補版の作成、回帰試験、外部サービスの実呼び出し、新規インストール、ネイティブ画面の受け入れ試験、正式版への移行には、[必須のリリース判定手順](../docs/release-gate.md)を参照してください。ソースのみの書き出しは引き続き利用できます。

## r9 の文書処理

r9 では、文書のテキスト層を端末内で抽出します。スキャンしたページ、単独の画像、Office 文書に埋め込まれた画像は、元の画素と出典の位置を保持したまま、タスクで選択した検証済みのモデルに渡せます。別の画像認識モデルを選ぶ必要はなく、事前の OCR も不要です。インストーラーに含まれるローカルの MinerU エンジンは、詳細設定で初期状態では無効になっています。インストール時に自動で有効にしたり、別のクラウドサービスを選択したりすることはありません。

この版には、ウェブ、利用者への質問、計画、成果物の提示、ワークスペースの変更に対応する公式 Harness プラグインをバージョン固定で収録しました。`runtime/harness/node_modules` にはロックファイルで固定した間接依存先まで含める必要があります。`@deepseek-ai` だけをコピーすると依存先が不足します。検索サービスの選択、実際の画像を使った動作確認、モデルの認証は利用環境ごとに行います。設定済みの状態は配布物に含めません。

r9 では、ビルド用と配置用のマニフェストを再生成する必要がありました。プログラムの更新時は外部に保存済みのアプリデータを保持します。インストーラーと付属ソースの両方から、アカウント、認証情報、文書、学習記録、試験時の状態を除外します。オフラインの模擬サービスで確認できるのは、呼び出し先の選択と画面の動作です。クラウドモデルや別の端末での受け入れ試験は別途必要です。

当時は `installer/build_document_release.py` を使用していました。r3 の `build_installer.py` は廃止されており、ファイルをコピーする前に新規ビルドを拒否します。以前のポータブル版 Python の固定構成も過去の記録です。文書処理に必要な依存関係は `document-runtime-requirements.txt` で固定し、検証済みの OCR 用 wheel ファイルは `reports/workspace-document-ocr-dependencies.json` に記録しました。

## ビルド入力の固定と検証に使っていた手順

以下は過去のコマンド例です。専用の Python に `-I -B` を指定し、パスはプロジェクトのルートからの相対パスで記述していました。成果物名とバージョンには新しい値を選び、最終版アプリのビルド、アンインストーラーの試験、対象ソフトウェアの受け入れ試験がすべて完了してから準備を始める手順でした。

```text
installer/build_document_release.py prepare
  --version 2026.10.12-r6.3-documents
  --artifact r6.3-documents-20261012
  --baseline installer/r6.2-documents-20261012/release/DeepSteam-Setup-2026.10.12-r6.2-documents-x64.payload.dat
  --baseline-sha256 74e8e6a5f1dc68a9508ca6da3f068fb6d28d7c407fdf1928d3fb08dd06f05b3f
  --program-manifest reports/FINAL-PROGRAM-MANIFEST.json
  --program-manifest reports/FINAL-ADDITIONAL-PROGRAM-MANIFEST.json
  --component-manifest reports/harness-runtime-files.json
  --component-manifest reports/mineru-licensed-runtime-files-20261012.json
  --native-receipt reports/FINAL-NATIVE-RECEIPT.json
  --acceptance reports/FINAL-SOFTWARE-ACCEPTANCE.json
  --uninstaller-report installer/FINAL-UNINSTALLER-BUILD/build-report.json
  --extra-share-file installer/REVIEWED-REPAIR-DIRECTORY/DeepSteam-REPAIR.zip
```

マニフェストの各項目には `source`、`target` または `path`、`bytes`、`sha256` を記載します。後から指定したマニフェストが以前の差分を置き換えます。ネイティブ版と OpenMAIC は最終構成のファイル一覧をすべて渡し、他のプログラムファイルは差分を指定します。パッケージの依存関係が変わった場合は、対象範囲内のリンクをすべて確認して一覧化し、`--junctions` で指定します。この準備処理は既存の成果物を保持し、配布先への展開や外部記憶媒体への書き込みは行いません。

Harness の文書ツールを同梱する版では、MinerU コンポーネントが `redistribution_status: verified`、バージョン `4.0.12`、`tool_only: true` を満たすことを記録します。オフラインの受け入れ試験で使用したワーカーの SHA は、配布対象と完全に一致する必要があります。標準構成では、MIT ライセンスの公式 llama.cpp サーバーを特定の版に固定して使用します。再配布の許諾が確認できていない Python ラッパー `mineru-llama-cpp` は含めません。基本構成と標準構成の文書解析用モデルはツール専用で、チャット用モデルとして選べません。`retired_components.py` は旧版に同梱されていた Qwen のファイルを除外します。利用者が追加した提供元やモデルは、この除外リストの対象外です。

コンパイル済みフロントエンドの全ファイル一覧と、固定済みの Harness および MinerU のランタイムと全依存先の一覧を渡します。`sessions` や `credentials` といった名称は、コンパイル済みの経路や SDK のソースにも現れるため、承認済みのビルド出力と依存コードのディレクトリ内に限って許可します。アカウントの状態を記録したファイル、データベース、ブラウザープロファイル、`.env` はどのディレクトリでも除外します。

準備が完了すると、固定した仕様のハッシュが表示されます。同じ `--version` と `--artifact`、および表示されたハッシュを使って、次の処理を順に実行していました。

```text
installer/build_document_release.py validate --version VERSION --artifact ARTIFACT --spec-sha256 HASH
installer/build_document_release.py build --version VERSION --artifact ARTIFACT --spec-sha256 HASH
installer/build_document_release.py share --version VERSION --artifact ARTIFACT --spec-sha256 HASH
```

アンインストーラーのビルド報告書には、対象のソースと一致する `source_sha256` に加え、`tests.passed: true` または全件合格した空でない試験一覧が必要です。一覧を使う場合は各 `checks` が正の数で、その合計が `total_checks` と一致する必要があります。確認済みのソースから新しいリリースバージョンのランチャーを作成し、古い実行ファイルは再利用しません。

`share` には最終パッケージの受け入れ試験の合格が必要です。固定した入力を検証し、付属ソースとライセンスを含む配布用ファイル 6 点を作業用ドライブに生成します。外部記憶媒体への配布は別工程です。`--extra-share-file` で追加した ZIP は SHA で固定して検証し、インストーラーと同じ場所に置いて最終チェックサム一覧に加えます。たとえば、旧版のアンインストール項目を単独で修復する ZIP を 7 点目として追加できます。

## 当時の必須検査

1. 固定したすべての OCR ファイル、設定、同梱モデル 3 ファイルを検証します。
2. PDF、DOCX、PPTX、XLSX、OCR の各パッケージが指定バージョンと一致することを確認します。複数バージョンの重複や、ホストのソースと実行用コピーの不一致は許可しません。
3. 変更のない圧縮済みの公開ペイロードを再利用します。利用者のデータベース、アカウント、非公開文書、インストール後の利用状況を記録するディレクトリは入力から除外します。
4. 最終ペイロードの全ファイルの SHA、ZIP の CRC、実際の Windows インストーラーの自己試験を確認します。
5. 最終パッケージから文書処理に必要な Python 環境と依存ファイルのみを、新しい一時フォルダーに展開します。対象は約 348 MB で、アプリ本体やモデルは含みません。最小限の環境変数で、展開した Python に `-I -B` を指定して実行します。
6. 実際のネイティブライブラリを読み込み、生成した PDF のテキスト、スキャンページの元の画素、Word のテキスト・表・画像、PowerPoint、表計算の数式文字列、Markdown、元の PDF ページ画像が取得・保持できることを確認します。ネットワーク通信はすべて遮断し、モデルは呼び出しません。試験用に生成した英語のスキャン画像を同梱するため、実行先で追加の言語フォントは不要です。
7. 今回作成した一時フォルダーを削除します。削除に失敗するとビルド報告書を成功扱いにできません。以前の試験で削除できなかったフォルダーの再処理や削除は行いません。

## 配布先での自己診断

当時のアーカイブには `installer/document-runtime-lock.json`、自己診断スクリプト、試験用データを収録しました。展開済みの配布環境では、同じ検査を次のコマンドで実行できます。

```text
runtime/python/python.exe -I -B scripts/check_document_runtime.py
```

自己診断は画面を起動せず、利用者のファイルも読み取りません。解析試験に合格しても、数式や図の意味、任意の品質のスキャンを常に正しく解釈できる保証はありません。原画像を参照できるようにし、処理が不完全な箇所や不確かな結果を明示する必要があります。別の実機へのインストールと画面操作、クラウドモデルの受け入れ試験の結果は別々に記録します。
