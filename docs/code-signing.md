# コード署名

Windows で配布するインストーラーと DeepSteam 自身の実行ファイルには、Authenticode 署名を付けます。署名があると、Windows の警告に発行元の名前が表示され、ダウンロード後に内容が変わっていないことも確認できます。

## 方式の選定（2026 年 12 月時点）

| 方式 | 費用 | 日本の個人開発者 | 判断 |
| --- | --- | --- | --- |
| Azure Artifact Signing（旧 Trusted Signing） | 月 9.99 ドル程度 | 個人は米国とカナダのみ。日本は組織だけが対象 | 使えません |
| SignPath Foundation（オープンソース向けの無償署名） | 無料 | 全構成要素が OSI 承認ライセンスであること、実績のある公開プロジェクトであることが条件。発行元は「SignPath Foundation」と表示 | 本リポジトリにはライセンス表記がなく、MinerU の追加条件もあるため対象外の見込み |
| Certum Open Source Code Signing（クラウド版） | 初年度 49 ユーロ | 可。発行元は「Open Source Developer, 氏名」 | 署名のたびにスマートフォンのワンタイムコードと専用アプリが必要で、CI の自動化に向きません |
| SSL.com IV コード署名証明書 + eSigner | 証明書 年 129 ドル、eSigner 月 20 ドル（月 20 回）。年払いは eSigner が 25% 引き | 可。政府発行の身分証と電話確認 | **採用** |

採用理由: 日本の個人が取得でき、鍵は SSL.com の HSM に置いたまま GitHub Actions から自動で署名できます（CA/ブラウザーフォーラムは 2023 年 6 月以降、鍵をハードウェアで保管することを求めています）。署名ツールはファイルのハッシュだけを送るため、1 GB を超えるインストーラーでもアップロードは発生しません。

SmartScreen の評判について: 2024 年以降は EV 証明書でも最初から警告が消えることはなく、OV/IV と同じく、同じ証明書で署名したリリースのダウンロード実績によって評判が蓄積されます。署名直後のリリースでは「発行元: 氏名」と表示されたうえで警告が出ることがあります。

## 署名の対象

1. `runtime\desktop\DeepSteam Desktop.exe`（Electron 本体の名前を変えたもの。未署名の場合だけ署名）
2. インストーラーとは別に保存するプログラムの複製。導入後の `DeepSteam.exe` と `Uninstall-DeepSteam.exe` はこの複製から作るため、署名が残ります
3. インストーラー全体（ペイロードを含む）

Python、Node.js、Chrome for Testing など、配布元が署名した実行ファイルには手を加えません。

## インストーラーの構造

```text
プログラム | プログラムの複製 | 複製の記録 (64 バイト) | ZIP ペイロード | 末尾の記録 (64 バイト) | [署名]
```

署名ツールは 8 バイト境界まで 0 を埋めてから証明書テーブルを末尾に追加し、PE ヘッダーのセキュリティディレクトリにその位置を書きます。インストーラーはその位置より前から末尾の記録を探します（`Package.ContentEnd`、`Package.FindTrailer`）。複製の記録には SHA-256 を入れ、`WriteBootstrap` が照合します。複製の記録がない古い構造も引き続き読めます。

ペイロードが 4 GiB を超えて `payload.dat` に分ける場合は、小さな EXE だけが署名されます。`payload.dat` は末尾の SHA-256 による照合だけです。

## ワークフローでの署名

`.github/workflows/windows-installer.yml` の Assemble ジョブで、`.github/ci/windows_signing_setup.ps1` が署名を準備し、`.github/ci/windows_sign.ps1` が 1 ファイルずつ署名します。署名後に、証明書の一致、タイムスタンプ（`http://ts.ssl.com`）の有無、`Valid` であることを確認します。

| 条件 | 署名 |
| --- | --- |
| `ES_USERNAME` などのシークレットがあり、`r*` タグまたは `release_tag` 指定、または `sign` を指定した実行 | SSL.com eSigner で署名します（1 回のビルドで 3 回分） |
| 上記以外 | 署名しません（月の署名回数をリリースのために残します） |
| `test_signing` を指定した実行 | その場で作った使い捨ての自己署名証明書で署名し、署名済みの構造を最後まで検査します。この実行からはリリースの下書きを作りません |

スモークテストは、署名されたインストーラーから導入した `DeepSteam.exe`、`Uninstall-DeepSteam.exe`、`DeepSteam Desktop.exe` が署名を保っていることを確認します。`tests/release/test_installer_signature_layout.py` は、小さな構造を実際の `signtool` で署名し、境界の 0 埋めがある場合とない場合、未署名、古い構造、複製の改ざんを検査します。

## 管理者が行う作業

1. SSL.com で IV（Individual Validated）コード署名証明書を注文し、本人確認を完了します。
2. eSigner の署名プランを契約し、証明書を eSigner に登録します。2 段階認証の TOTP シークレット（QR コードの元の文字列）を控えます。
3. リポジトリの Settings → Secrets and variables → Actions に次のシークレットを登録します。
   - `ES_USERNAME`: SSL.com のユーザー名
   - `ES_PASSWORD`: SSL.com のパスワード
   - `ES_TOTP_SECRET`: eSigner の TOTP シークレット
   - `ES_CERT_THUMBPRINT`: 任意。証明書が複数あるときに使う拇印
4. `sign` を指定してワークフローを手動で実行し、署名を確認してからリリースに使います。

認証情報はシークレットにだけ保存し、リポジトリや文書には書きません。
