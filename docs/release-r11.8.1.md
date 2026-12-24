# DeepSteam r11.8.1（2026.12.23-r11.8.1）

r11.7 の公開後に `main` へ入った変更をまとめた版です。実際の OpenAI と DeepSeek のモデルでアプリ全体を使い、見つけた不具合を直しました。変更の一覧は [RELEASE.md](https://github.com/johana425a/mult/blob/main/RELEASE.md#main-after-r11-7) にあります。

**プレリリースです。** ビルド、新規インストール、旧版からの引き継ぎは、GitHub Actions の Windows 環境で自動確認しています。家庭のパソコンでの確認はこれからです。安定版は引き続き r11.6.8 です。

**この版と r11.8 は使わないでください。** どちらも下書きだけの版で、公開していません。この版では、旧版から会話を引き継ぐと、どの質問にも答えられなくなります（[issue 67](https://github.com/johana425a/mult/issues/67)）。[r11.9.1 Super](release-r11.9.1super.md) で直しています。以下は、当時用意した説明の記録です。

r11.8 には、別の不具合もありました。旧版からの引き継ぎが途中で止まると、その後に新しい版で書いた会話や授業が、次の起動で消えることがありました。この版で直しています。

## 主な変更

- **旧版からの引き継ぎ**　初回起動時に、r11.6 や r11.7 の学習記録、復習の予定、会話、作業スペース、授業の記録、設定を複製します。
- **OpenAI のモデル**　思考の強さを選ぶとアプリの決まりがモデルに届かない問題と、本、読書中の小テスト、翻訳、語彙、図解がいつも失敗する問題を直しました。GPT-6 で会話が始められない問題も直しています。
- **DeepSeek の思考の強さ**　選んだ強さが要求に入っていなかった問題を直しました。
- **授業と問題**　授業を資料と照らし合わせて直します。計算の答えやモデルの下書きは、答える前に見えません。
- **今日やること**　最初の画面に、期限を迎えた復習、次に学ぶ内容、最近の誤答が並びます。
- **風景のある二つのテーマ**　テーマ「Default」と「Cream」を、夜の川と月の「春江花月夜」と、赤い日の出の「江花红胜火」に作り替えました（[ADR 0090](https://github.com/johana425a/mult/blob/main/docs/adr-0090-scenic-themes.md)）。
- **欠けていた部品**　教室のデータベースと PowerPoint の取り込みに必要なパッケージを同梱しました。インストーラーは約 0.98 GB に減り、Windows Defender の監視が有効でも短い時間で入ります。

## インストール

1. `DeepSteam-Setup-2026.12.23-r11.8.1-x64.exe` をダウンロードします。Windows 10/11 の 64 ビット版が対象です。
2. 下記の SHA-256 と一致することを確認してから実行します。
3. コード署名がないため、Windows SmartScreen の警告が出ることがあります。「詳細情報」から「実行」を選んでください。
4. 旧版を終了してから、新しい版を起動します。

旧版は上書きせず、別のフォルダーに入ります。旧版とそのデータは変更しないため、新しい版に問題があれば旧版に戻れます。

次のものは引き継がれません。平文で保存されていたためです。初回起動の後に入力し直してください。

- DeepSeek の接続画面以外で入力した API キー（OpenAI、Claude、検索、音声、埋め込みなど）
- MCP サーバーの設定に書いたトークン

DeepSeek の接続画面で保存したキーは Windows のアカウントで暗号化されているため、そのまま引き継がれます。ChatGPT アカウントのサインインも引き継がれます。

## 確認した範囲

- GitHub Actions の Windows 環境で、リポジトリのソースだけから全体をビルドし、新規インストール、起動、停止、アンインストールを確認
- 公開中の r11.6.8 と r11.7 からの引き継ぎと、旧版が変わらないこと
- r11.7 からの引き継ぎが途中で止まった場合に、新しい版で書いた記録が消えないこと
- Linux 上のデスクトップ版で、実際の OpenAI と DeepSeek のモデルを使った会話、読書、授業、本、問題、調査レポート

まだ確認していないこと：家庭の Windows パソコン、Claude のモデル、ChatGPT アカウントでの接続、音声と画像の生成サービス、コード署名。

## English summary

Pre-release of DeepSteam r11.8.1 for Windows 10/11 x64. It brings over learning records, chats, workspaces and settings from r11.6 or r11.7 on first launch and leaves the older installation unchanged. It fixes faults found with real OpenAI and DeepSeek models, redraws two themes, and ships parts that r11.7 lacked. API keys that older versions stored as plain text (every provider but the DeepSeek connection) are not carried over; enter them again. Not yet checked on a home computer.
