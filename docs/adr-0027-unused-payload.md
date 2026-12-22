# ADR 0027 使わない同梱ファイルをインストーラーから外す

## 背景

r11.7 のインストーラーは 1.26 GB で、82,987 ファイル、3.08 GB を展開します。中身を調べると、依存パッケージに付いてくるだけで、DeepSteam のどの画面や処理からも読み込まれないファイルが約 3 割ありました。インストールでは全ファイルを展開してハッシュを照合するため、使わないファイルもそのまま待ち時間になります。

## 決定

外すファイルを決めるのは `installer/unused_payload.py` だけです。`.github/ci/windows_build.py` の `package` が、画面の部品を展開した直後、リンクの作成とビルド記録の計算より前に一度だけ呼び出します。そのため、ビルド記録、`payload-manifest.json`、インストール後の内容は常に一致します。

規則は、場所かファイルの種類を一つずつ指定し、理由を添えます。大きさや名前からの推測では外しません。

| 外すもの | 使わない理由 |
|---|---|
| `deeptutor_web`（DeepTutor 標準の画面） | DeepSteam は `runtime/native-frontends` の画面を表示する |
| `hyperframes-resource-producer` | Linux 用のリソースサービス（`resource-main.ts`）専用の、二つ目の動画レンダラー |
| `node_modules` の型定義、ソースマップ、デバッグ情報 | 開発時にだけ使う |
| 同じ書体の `.woff2` がある `.woff` | 同梱のブラウザーは `.woff2` を読み込む |
| 表示言語（ADR 0019）以外の Chromium の言語ファイル | ない言語は en-US で表示される |
| botocore の AWS サービス定義（Bedrock と認証を除く） | LiteLLM から到達できるのは Bedrock と認証だけ |
| 教室サーバーの TypeScript ソース（`public/` を除く） | 起動するのはコンパイル済みの `.next` |
| LiteLLM が持つトークナイザーの表 3 つ | `runtime/tiktoken-cache` の検証済みの表を使う。Windows 用の配布物では改行が変換されて壊れている |
| LiteLLM の管理画面、OpenCV の動画用 DLL、ARM64 用の端末ライブラリ、MuPDF の C ヘッダー、Pythonwin | 起動も読み込みもしない |

DeepTutor 標準の画面は、`native-frontend.json` がないときの代替にもなっていました。DeepSteam ではない画面が黙って開くより、修復を案内する方が適切なので、`scripts/deeptutor_runtime.py` の代替経路は削除しました。

## 残すもの

次のものは大きいものの、利用者が使える機能につながっているため外しません。

- Chrome for Testing：動画の書き出しと、エージェントのブラウザー操作で使います。画面のない小型版（headless shell）は約 120 MB 小さくなりますが、HDR 動画の処理は通常のウィンドウで Chrome を起動するため、置き換えません。
- LiteLLM と boto3：ナレッジベースの PageIndex（ローカル）が使います。
- FFmpeg と ffprobe、npm、pip：動画と音声の取り込み、拡張機能の導入で使います。

依存パッケージを更新したときは、`unused_payload.py` の規則と、CI の「unused」の行に出る件数を見直してください。

## 確認

- `tests/release/test_unused_payload.py`：外すファイルと残すファイル、空のフォルダーが残らないこと、すべての表示言語が残ること、DeepSteam のソースと必須の端末ライブラリが対象にならないことを確認します。
- `windows-installer` ワークフロー：別の Windows 環境で、導入（オフライン OCR、画像処理、文書ライブラリの自己検査を含む）、6 つのサービスの起動、停止、アンインストール、r11.6.8 からの移行を確認します。
- `.github/ci/feature_probe.py`：導入したアプリで、外したファイルの近くにある機能を実際に動かします。対象は、ローカルの PageIndex による索引作成、DeepTutor の全モジュールの読み込み、端末、デスクトップ操作のドライバー、エージェントのブラウザー、2 つの画面の全フォント、音声付き動画の書き出しです。モデルの応答は固定データで代用します。
- `.github/ci/payload_trace.py`：起動から機能の確認までの間に開かれたファイルを調べ、規則に該当するファイルが一つでも開かれていれば失敗にします。規則を変えるときは、変更前のインストーラーに対して実行してください（ワークフローの `reuse_run`）。変更後のインストーラーには該当するファイルが残っていないため、読み込もうとして失敗したことしか分かりません。
