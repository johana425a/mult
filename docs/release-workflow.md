# リリースの手順

二つの手順を、意図的に分けて運用します。

## 短い手順　日々の修正

```text
edit critical files
-> sync the test build and restart the test instance
-> browser / Playwright / error-test
-> commit
```

この手順では、1.5 GB のインストーラーは作成しません。更新するのは、動作中のインストール環境とフロントエンドのミラーだけです。

`scripts/smoke_gate.ps1` は、コミット前に最低限満たすべき確認です。

```text
py_compile
source/mirror gate
optional Vitest (-WithFrontend)
```

## リリースの手順　配布するときだけ

次の条件をすべて満たした後にだけ実行します。

```text
working tree is clean
the relevant error-test report passed
version identity is agreed
```

その後、次の順に進めます。

```text
build frontend
-> build payload excluding optional MinerU
-> self-test + CRC + entry-policy
-> empty-directory install
-> prepare_install.py 12/12
-> regenerate PACKAGE-STATUS.json and SHA256SUMS.txt
-> rebuild outer ZIP
```

リリースの生成物は、動作中のインストール環境が変わったことの証拠にはなりません。配信されているバンドルを別に確認してください。

## バージョン管理

- 動作の修正は、新しいインストーラーを作らずに、動作中のインストール環境へ反映できます。
- インストーラーの再作成はリリースとして扱います。識別情報を更新し、再作成し、何もない状態からインストールし直します。
- 以前のインストーラーを、現在の修正を含むものとして示さないでください。

## GitHub Actions での候補版のビルド

`.github/workflows/windows-installer.yml` は、新しくチェックアウトしたソースだけから Windows 用インストーラーの候補版を作成し、別の新しいランナーで導入から削除までを確認します。ここで作るものは**未公開の候補版**です。成果物は 7 日で消えるワークフローの成果物として保存します。

タグ `r*` をプッシュするか、手動実行で `release_tag` を指定した場合だけ、確認を通ったインストーラーを GitHub の**下書きのプレリリース**に添付します。事前に、インストーラーの版番号をタグと一致させ、`docs/release-<タグ>.md` を用意してください。公開は担当者が内容を確認してから手動で行います。同じ名前のリリースがすでにある場合、下書きのジョブは上書きせずに失敗します。

ジョブは次の順に進みます。処理の本体は `.github/ci/windows_build.py` と `.github/ci/windows_smoke.ps1` です。

| ジョブ | 内容 |
| --- | --- |
| DeepTutor frontend | 固定した Node.js で `npm ci` を実行し、`scripts/deeptutor_frontend_build.py --auth-enabled false` で画面をビルドします。 |
| OpenMAIC classroom | `packageManager` で固定した pnpm で `pnpm install --frozen-lockfile` と `pnpm run build` を実行します。ビルド時の環境変数は `scripts/openmaic_runtime.py` の起動環境と同じです。pnpm のディレクトリー接続は一覧として記録します。 |
| Assemble and build installer | 実行環境を組み立て、使わない同梱ファイルを外し（[ADR 0027](adr-0027-unused-payload.md)）、実行時に読み込むパッケージがそろっていることを確かめ（[ADR 0028](adr-0028-runtime-packages.md)）、同梱の Python で `installer/build_standalone_release.py --candidate-only` を実行します。インストーラーの自己診断までをこのジョブで行います。 |
| Installer folder choice (compiled) | インストーラーをコンパイルし、フォルダーの選択、12 言語の文言、ショートカット、署名後の構造を確認します。画面の描画結果は `installer-previews` に保存します。 |
| Install, start, health, stop, uninstall | 新しいランナーで自己診断、空のフォルダーへの導入（`--install-to <folder> --no-launch`）、`installer/competition_self_check.py`、`Start-DeepSteam.ps1 -NoBrowser`、各サービスの応答確認、停止と再起動、機能の確認（`.github/ci/feature_probe.py`）、停止、アンインストール画面の操作を順に行います。`.github/ci/payload_trace.py` は、その間に開かれたファイルを記録します。 |
| Upgrade from r11.6.8 / r11.7 keeps learner data | 公開中の r11.6.8 と r11.7 を、それぞれ別のランナーにインストールして合成の学習データを作り、候補版を隣に入れて起動します。データの引き継ぎと、旧版が変わっていないことを確認します。r11.7 からは、引き継ぎを途中で止める確認も三つ行います（複製中に旧版のファイルが変わる場合、引き継ぎのプロセスが一度終了する場合、やり直しのプロセスも終了する場合）。止まった後に新しい版で記録を書き、もう一度起動して、新しい記録が残っていることを確かめます（`.github/ci/upgrade_interrupt.py`）。合格しないと下書きのリリースは作成されません。 |
| Time two installers on one runner | `reuse_run` と `compare_run` の両方に実行 ID を指定したときだけ、このジョブを動かします。2 つのインストーラーを同じランナーに交互に入れ、導入、起動、停止の時間を `.github/ci/windows_compare.ps1` で測ります。ランナーでは止まっている Windows Defender の監視を有効にした場合も、家庭の PC に近い条件として測ります。このときは、Defender が時間をかけたファイルの一覧も記録します。ランナーの速さは実行ごとに 2 倍ほど違うため、別々の実行の時間どうしは比べません。 |
| Upgrade from the installer of run … keeps learner data | `older_run` に実行 ID を指定したときだけ動きます。公開していない版（例：r11.8.1）のインストーラーを、その版を作った実行から受け取り、同じアップグレード検査を行います。`reuse_run` も指定すると、作り直さずに既存の候補を検査します。このときは、公開版からのアップグレード検査と導入の検査は行いません。 |

導入とアップグレードの検査は、家庭の PC と同じ条件にします。GitHub のランナーは 260 文字以上のファイルの場所を受け付けますが、設定を変えていない Windows は受け付けません。そこで、検査の前に `LongPathsEnabled` を無効にします。導入の検査では、D ドライブのない PC でセットアップが選ぶ `%LOCALAPPDATA%\Programs\DeepSteam` に入れます（[ADR 0034](adr-0034-deeptutor-upstream-fixes.md)）。

ビルドしたインストーラーを使うジョブは、すべて `.github/ci/installer_artifact.py` で受け取ります。GitHub が記録した SHA-256 と照合し、途中で切れていれば 3 回まで受け取り直し、それでもそろわなければ、その場で失敗します。壊れたダウンロードを、インストーラーの不具合と取り違えないためです。

取得する依存物はすべて固定した公式の配布元から入手し、ハッシュを照合します。

- Python 3.13 の埋め込み版、pip、各パッケージ: `installer/python-runtime-manifest.json` の URL と SHA-256
- 文書処理と OCR のパッケージ、`tzdata`: `installer/document-runtime-requirements.txt` と `requirements-demo.txt` の版を PyPI で取得し、PyPI が公開するハッシュと照合
- Node.js と Chrome for Testing: `installer/vendor-runtime-manifest.json`
- Electron: `installer/build_desktop_runtime.py` に記載した SHA-256
- npm と pnpm のパッケージ: 各ディレクトリーのロックファイル
- トークナイザーの表: `scripts/offline_tokenizer.py` に記載した SHA-256
- FFmpeg: `scripts/render_runtime.py` と同じ Gyan 版と公開元の SHA-256。ワークフローの `FFMPEG_VERSION` と `FFMPEG_SHA256` で版を固定します。

任意の MinerU 実行環境とモデルは含めません。ビルド結果は `installer/compiled-source.json` に記録し、`installer/release_runtime_binding.py` がソースとの対応を検査します。

コード署名の方式、署名する条件、管理者が登録するシークレットは [コード署名](code-signing.md) にまとめています。

## テストの自動実行

`.github/workflows/backend-tests.yml` は、`main` へのプッシュとプルリクエストで、インストーラーと同じ Python 実行環境を使って Windows でテストを実行します。テストはファイルごとに別のプロセスで動かし、結果を `backend-test-results` に 7 日間保存します。手動実行では `paths` で対象を絞れます。

同じワークフローのほかのジョブは次のとおりです。

| ジョブ | 内容 |
| --- | --- |
| `Host and desktop suites` | `integration/harness`、`desktop`、`tests` の `.test.mjs` と `.test.cjs` を、インストーラーと同じ Python と Harness を使って Windows で実行します。結果は `host-test-results` に 7 日間保存します |
| `Classroom suites` | OpenMAIC の `pnpm test` を Linux で実行します |
| `Chat page suites` | 会話画面の型検査、部品とライブラリのテスト、画面とバックエンドの対応を確かめる `tests/*.test.mjs` の 7 ファイルを Linux で実行します |

`tests`、`integration`、`desktop`、`installer`、`scripts`、`reports`、`upstream/DeepTutor/deeptutor` に置いた新しいテストは、ファイル名が `test_*.py`、`*.test.mjs`、`*.test.cjs` の形なら自動的に対象になります。`tests/*.test.cjs` の 8 ファイルは、初期のビルド済み画面をファイル名のハッシュで読むため、今のビルドでは動きません。対象から外したファイルの一覧は `.github/ci/backend_tests.py` にあります。DeepSeekHarness の公式版に付属するテストは実行していません。

## 自動確認の対象外

これらの確認では、モデルの認証情報を使いません。会話、授業生成、デスクトップ画面の表示、実際のモデルによる推論は確認の対象外です。リリースの判定には、前述の手順と `docs/release-gate.md` の検査が引き続き必要です。
