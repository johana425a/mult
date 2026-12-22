# ADR 0028 実行時に読み込むパッケージをビルドで確かめる

## 背景

r11.7 のインストーラーには `runtime/pglite` が入っていませんでした。r11.6.8 には入っていましたが、r11.7 から使い始めた `.github/ci/windows_build.py` に、`runtime-dependencies/pglite` を組み込む処理がなかったためです。教室サーバーのデータベースは一度も開かず、1 秒ごとの再試行のたびに `Cannot find module '@electric-sql/pglite'` がログへ書き込まれ、ログが 1 日で 15 MB を超えました。

同じ方法で調べると、もう一つ欠けていました。エージェントが PowerPoint を取り込むワーカー（`import-pptx-worker.mjs`）は、`linkedom` と `@openmaic/importer` を見つけられず、必ず失敗していました。

どちらも、バンドラーが確認しない読み込み方です。画面と教室サーバーの通常の import はバンドラーが確認しますが、実行時に組み立てたパスと、単独のファイルとして起動するワーカーは対象外です。サービスの応答確認は成功するため、CI でも気付けませんでした。

データベースが動いても、使われなくなった素材の削除は動きませんでした。15 分ごとの処理（`asset-collector-schedule.ts`）が、内蔵データベースのアドレス `pglite:` でも PostgreSQL のサーバーへ接続しようとし、毎回 `ECONNREFUSED 127.0.0.1:5432` で失敗していたためです。

## 決定

- 組み込むのは `.github/ci/windows_build.py` だけです。`package` が `runtime-dependencies/pglite` をロックファイルから導入して `runtime/pglite` に置き、`classroom` がワーカーの二つのパッケージへのリンクを記録します。
- 欠けていないことを確かめるのは `.github/ci/runtime_modules.mjs` だけです。バンドルされない入口から相対 import をたどり、すべてのパッケージを Node と同じ探し方で確認します。実行時にパスを組み立てるものは一覧に書きます。一つでも見つからなければ、ビルドを止めます。使わないファイルを外す処理（[ADR 0027](adr-0027-unused-payload.md)）の後に実行するため、外しすぎも見つかります。
- 一定間隔で再試行する処理の失敗は、`lib/logger.ts` の `createRepeatedFailureLog` を通して記録します。最初の 1 回と内容が変わったときはすぐに書き、同じ失敗が続く間は 10 分に 1 回、回数を添えて書きます。セッションの割り当てと資料の抽出の二つの処理が対象です。
- 内蔵データベースを開くのは `server-provider.ts` だけです。同じフォルダーを二重に開くとデータが壊れるおそれがあるため、素材の削除も同じ接続を使います。アドレスの判定は `deepsteam-local-pool.ts` の `isDeepSteamLocalDatabase` にまとめます。

`runtime-dependencies/` にパッケージを追加するときは、組み込む処理と確認の一覧の両方に書きます。

## 確認

- `tests/release/test_runtime_modules.py`：欠けたパッケージと、それを必要とするファイルの名前が示されること、`runtime-dependencies/` のすべてが組み込まれて確認されること、ADR 0027 の規則がデータベースのファイルを外さないことを確認します。
- `upstream/OpenMAIC/tests/deepsteam-repeated-failure-log.test.ts`：毎秒続く失敗が 9 分間で 1 回だけ記録されること、別の失敗と、回復後の失敗はすぐに記録されることを確認します。
- `upstream/OpenMAIC/tests/deepsteam-embedded-asset-cleanup.test.ts`：実際の内蔵データベースで、授業が使わない素材だけが消え、授業が使う素材が残り、処理中の問い合わせにも答えることを確認します。
- `.github/ci/feature_probe.py`：導入したアプリで、教室のデータベースへの問い合わせ、PowerPoint の取り込み、使われない素材の削除を実際に行い、全サービスのログに「モジュールが見つからない」記録がないことを確認します。
