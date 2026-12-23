# DeepSteam r11.9（2026.12.23-r11.9）

r11.8.1 の後の修正をまとめた版です。モデルが知識を間違えて説明する原因を直し、長い資料を最後まで読むようにしました。変更の一覧は [RELEASE.md](https://github.com/johana425a/mult/blob/main/RELEASE.md#main-after-r11-7) にあります。

**プレリリースです。** ビルド、新規インストール、旧版からの引き継ぎは、GitHub Actions の Windows 環境で自動確認しています。安定版は引き続き r11.6.8 です。

## 主な変更

- **質問をよく読んでから答える**　同じモデルに直接聞くと正しいのに、DeepSteam の中では間違えることが増えていた原因を三つ直しました（[ADR 0093](https://github.com/johana425a/mult/blob/main/docs/adr-0093-a-question-is-read-before-it-is-answered.md)）。
- **参考答案をもう一度確かめる**　書き終えた問題を同じモデルがもう一度解き、答えや解説の誤りを直してから出します。解き直しても答えが合わない問題は出しません（[ADR 0095](https://github.com/johana425a/mult/blob/main/docs/adr-0095-a-question-is-read-again.md)）。
- **回答をもう一度確かめる**　回答を書き終えた後に同じモデルが読み直し、間違いがあれば回答の下に「更正」として正しい内容を足します。確かめている間も、次の質問を送れます（[ADR 0098](https://github.com/johana425a/mult/blob/main/docs/adr-0098-an-answer-is-read-again.md)）。
- **数式を最後まで描く**　単位や物質の名前が記号のまま表示される問題と、手順や引用の中の数式が前後の文章を崩す問題を直しました。幅の広い数式は横に動かして読めます（[ADR 0078](https://github.com/johana425a/mult/blob/main/docs/adr-0078-answers-as-written.md)）。
- **長い資料を最後まで読む**　長い PDF、Word、電子書籍を、要約、出題、調査レポートのどれでも終わりまで読みます。スキャンの文字の読み取りは会話の裏で進みます（[ADR 0089](https://github.com/johana425a/mult/blob/main/docs/adr-0089-only-the-pages-a-step-needs.md)、[ADR 0092](https://github.com/johana425a/mult/blob/main/docs/adr-0092-a-task-with-many-files.md)）。
- **授業は選んだモデルで作る**　授業の画面で選んだモデルが使われず、いつも既定のモデルが作っていた問題を直しました。
- **計算やファイルの一覧で許可を求めない**　計算は専用の計算機能で行い、単位の取り違えも指摘します。資料を一覧にするだけのコマンドも、実行の許可を尋ねずに済むようにしました（[ADR 0088](https://github.com/johana425a/mult/blob/main/docs/adr-0088-arithmetic-without-permission.md)）。
- **キーを読める形で残さない**　API キーと ChatGPT のサインインを、Windows のアカウントで保護して保存します（[ADR 0091](https://github.com/johana425a/mult/blob/main/docs/adr-0091-keys-sealed-for-the-windows-account.md)）。
- **会話とデスクトップ版**　失敗した回答の続き、画像の添付、コピー、フォルダーの読み込みなど、会話の途中で起きる不具合を直しました。
- **記憶のページ**　読んでいない記録を「読んだ」と数える問題を直し、画面の言葉をわかりやすくしました（[ADR 0096](https://github.com/johana425a/mult/blob/main/docs/adr-0096-live-progress-and-read-marks.md)、[ADR 0097](https://github.com/johana425a/mult/blob/main/docs/adr-0097-pages-in-the-learners-words.md)）。
- **三次元の図**　インターネットにつながらない場所でも表示します。

## インストール

1. `DeepSteam-Setup-2026.12.23-r11.9-x64.exe` をダウンロードします。Windows 10/11 の 64 ビット版が対象です。
2. 下記の SHA-256 と一致することを確認してから実行します。
3. コード署名がないため、Windows SmartScreen の警告が出ることがあります。「詳細情報」から「実行」を選んでください。
4. 旧版を終了してから、新しい版を起動します。

旧版は上書きせず、別のフォルダーに入ります。初回起動時に、学習記録、復習の予定、会話、作業スペース、授業の記録、設定を複製します。旧版とそのデータは変更しないため、新しい版に問題があれば旧版に戻れます。

API キーと ChatGPT のサインインも引き継がれ、入力し直す必要はありません。MCP サーバーの設定に書いたトークンだけは引き継がれないので、初回起動の後に入力し直してください。

## 確認した範囲

- GitHub Actions の Windows 環境で、リポジトリのソースだけから全体をビルドし、新規インストール、起動、停止、アンインストールを確認
- 公開中の r11.6.8 と r11.7 からの引き継ぎと、旧版が変わらないこと
- 引き継ぎが途中で止まった場合に、新しい版で書いた記録が消えないこと
- Linux 上のデスクトップ版で、実際の OpenAI と DeepSeek のモデルを使った確認

まだ確認していないこと：家庭の Windows パソコン、Claude のモデル、ChatGPT アカウントでの接続、音声と画像の生成サービス、コード署名。

## English summary

Pre-release of DeepSteam r11.9 for Windows 10/11 x64. It fixes three causes of wrong explanations that the same model did not give when asked directly, reads long PDF, Word and EPUB files to the end for summaries, quizzes and reports, writes a lesson with the model that was chosen for it, and keeps API keys sealed for the Windows account. Learning records, chats, workspaces, settings and API keys come over from r11.6, r11.7 or r11.8.1 on first launch; the older installation stays unchanged. Tokens in MCP server settings must be entered again. Not yet checked on a home computer.
