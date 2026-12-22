# DeepSteam r11.7（2026.12.21-r11.7）

DeepTutor と OpenMAIC を DeepSeek Harness の上で動かす Windows 版の学習アプリです。この版は「どんな使い方をしても会話が途切れず、学習者にエラーを見せない」ことを目標に、会話、承認、起動の各経路を見直しました。変更の詳細は [RELEASE.md](https://github.com/johana425a/mult/blob/main/RELEASE.md) にあります。

**プレリリースです。** クリーンな環境からのビルドと、インストールから起動、アンインストールまでの自動確認は済んでいます。実際の画面表示と実モデルでの会話は、まだ実機で確認していません。安定版は引き続き r11.6.8 です。

## 主な変更

- **会話が途切れない**　通信の失敗や応答の遅れは画面に出さずに自動で再試行し、それでも答えられないときは途中までの回答を残して「再試行」と「続ける」を表示します。停止した直後に送信しても、前の処理が新しい会話を上書きしません。
- **承認の徹底**　ファイル操作、拡張機能、MCP、修復の各カードを本人の操作だけで承認できるようにし、偽のカードや古いカードへの回答を受け付けません。
- **起動の改善**　起動に失敗したときは原因を一文で示し、「再試行」と詳細のコピーを用意しました。モデルが使える状態なら前回のページをそのまま開きます。初めてウィンドウを閉じるときは、トレイに残すか終了するかを選べます。
- **表示と翻訳**　画面の動き（Windows のアニメーション効果の設定に対応）を整え、DeepTutor の英語と中国語、教室の 12 言語の翻訳をそろえました。
- **インストーラー**　インストール先に旧版がある場合は上書きせず、隣に `DeepSteam-r11.7` フォルダーを作って新版を入れます。アンインストール後にインストーラーのファイルが残らないようにしました。

## インストール

1. `DeepSteam-Setup-2026.12.21-r11.7-x64.exe`（約 1.2 GB）をダウンロードします。Windows 10/11 の 64 ビット版が対象です。
2. 下記の SHA-256 と一致することを確認してから実行します。
3. コード署名がないため、Windows SmartScreen の警告が出ることがあります。「詳細情報」から「実行」を選んでください。
4. 初回起動時に、モデルの接続画面で DeepSeek の API キーを入力します。

r11.6 を使っている場合、旧版とその学習記録はそのまま残り、新版は別のフォルダーに入ります。旧版の学習記録は新版へ自動では移りません。新版の動作を確認してから、旧版は Windows の「設定」→「アプリ」からアンインストールできます。

## 確認した範囲

- GitHub Actions の Windows 環境で、リポジトリのソースだけから全体をビルドし、インストーラーの自己検査に合格
- 別の新しい Windows 環境で、無人インストール、起動、6 つのサービスの応答、停止、アンインストールを確認（学習データは残り、プログラムはすべて削除）
- 画面側のテスト（型検査、lint、669 件と 900 件の単体テスト、本番ビルド）、会話と承認のテスト

まだ確認していないこと：実機での画面表示、実際の DeepSeek モデルでの会話、Windows 11 の実機、コード署名。不具合があれば Issues にお寄せください。

## English summary

Pre-release of DeepSteam r11.7 for Windows 10/11 x64: conversations recover from provider failures without showing errors, approval cards accept only the learner's own action, calmer startup, and an installer that installs next to an older version instead of over it. Built from a clean checkout on GitHub Actions and smoke-tested (install, start, health checks, stop, uninstall). Not yet checked on a real desktop with a real model. r11.6.8 remains the stable release.
