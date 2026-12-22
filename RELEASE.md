# DeepSteam デスクトップ版　2026年12月21日の統合更新（r11.7）

`2026.12.21-r11.7` は、`main` で進めていた習熟度学習の強化（r11.6.9〜r11.6.17 と 12 月の引き継ぎ作業）と、同日に公開したデスクトップ版の修正を一本にまとめた版です。さらに「どんな使い方をしても会話が途切れず、学習者にエラーを見せない」ことを目標に、会話の各経路を見直しました。

r11.7 は 2026年12月22日に[プレリリース](https://github.com/johana425a/mult/releases/tag/r11.7)として公開しました。安定版は引き続き [r11.6.8](https://github.com/johana425a/mult/releases/tag/r11.6.8-settings) です。

<a id="main-after-r11-7"></a>

## r11.7 の公開後に `main` へ入った変更（未リリース）

2026年12月22日に統合した次の変更は、公開中の r11.7 のインストーラーには入っていません。`main` の版番号は、次の版を決めるまで `2026.12.21-r11.7` のままです。

PR 24、26～29、31、33、34 の変更は、まとめて確認したうえで [PR 32](https://github.com/johana425a/mult/pull/32) として統合しました。PR 28、29、33 のその後の修正は [PR 36](https://github.com/johana425a/mult/pull/36) に含まれ、PR 26 の残りの修正は [PR 26](https://github.com/johana425a/mult/pull/26) 自体の統合で入りました。PR 28 の残りの修正と PR 37 は、実際のモデルを使った確認で見つけた不具合の修正と一緒に [PR 39](https://github.com/johana425a/mult/pull/39) として統合しました。PR 41、42、44、45、46 は、実際のモデルで見つけた不具合の修正と一緒に [PR 47](https://github.com/johana425a/mult/pull/47) として統合しました。

### 学習者に見える変更

- **旧版からの引き継ぎ**　新版の初回起動時に、旧版の学習記録、復習の予定、会話、作業スペース、授業の記録、設定を複製します。旧版は変更しません。平文で保存されていた API キーは移さず、入力し直してもらいます（[ADR 0020（引き継ぎ）](docs/adr-0020-previous-install-migration.md)、[PR 18](https://github.com/johana425a/mult/pull/18)）。
- **最初の画面「今日」**　期限を迎えた復習、各学習経路の次の学習目標、48 時間以内の誤答を一か所に表示します。日付が変わって最初に起動したときに開き、同じ日のうちは前回のページに戻ります（[ADR 0020](docs/adr-0020-today-home.md)、[PR 12](https://github.com/johana425a/mult/pull/12)）。
- **復習の予定を一つに**　同じ誤答に二つの復習日が付いていた状態を解消しました。学習目標に結び付いた問題を練習ページで復習すると、その学習目標の証拠になります。練習ページの「習得済み」という表示は「覚えている」に変えました（[ADR 0019](docs/adr-0019-one-learning-record.md)、[PR 10](https://github.com/johana425a/mult/pull/10)）。
- **授業の最後の小テスト**　新しく作る授業は 3～5 問の小テストで終わり、記述式を 1 問以上含みます。回答は学習記録に一度だけ入り、誤答と部分正解は復習カードになります。既存の授業には追加しません（[ADR 0021](docs/adr-0021-lesson-closing-quiz.md)、[PR 14](https://github.com/johana425a/mult/pull/14)）。
- **12 言語の表示**　インストーラー、アンインストーラー、起動画面、デスクトップのダイアログを、授業の画面と同じ 12 言語で表示します。英語や日本語の Windows で停止用などのショートカットが作成されない問題も直しました（[ADR 0019（表示言語）](docs/adr-0019-launcher-languages.md)、[PR 17](https://github.com/johana425a/mult/pull/17)）。
- **画面の読み込み**　翻訳と重い部品を必要なときに読み込み、すべての対象画面が容量の予算に収まりました。共通の外枠は 784 KB から 114 KB になりました（[ADR 0023](docs/adr-0023-web-route-loading.md)、[PR 16](https://github.com/johana425a/mult/pull/16)）。
- **授業の中止と資料の扱い**　授業を終えた後にマイクや文字起こしが続く問題と、前の授業の描画が次の授業に混ざる問題を修正しました。長い資料は切り詰めず、収まらない場合は範囲を狭めるよう求めます（[ADR 0022](docs/adr-0022-classroom-cancellation-and-capacity.md)、[PR 11](https://github.com/johana425a/mult/pull/11)）。
- **根拠のない「確認済み」を防ぐ**　調べていないのに「確認した」「資料によると」と書いた回答は、一度だけやり直し、それでも根拠がなければ未確認の注記を付けます。チャット、読書、Partner、個別学習が対象です。授業では注記だけを付けます（[ADR 0024](docs/adr-0024-evidence-before-claims.md)、[PR 20](https://github.com/johana425a/mult/pull/20)）。
- **学習状況は記録を読んでから答える**　学習状態、進度と習得度、間違えた問題を尋ねると、そのターンに対応する記録を読んでから答えます。記録が空の場合も、読んで確かめます。別のツールを使っただけでは、読んだことになりません。実際にツールを使った回答まで取り下げていた誤判定も直しました（[ADR 0024](docs/adr-0024-evidence-before-claims.md)、[PR 30](https://github.com/johana425a/mult/pull/30)、[PR 34](https://github.com/johana425a/mult/pull/34)）。
- **習得済みは本人の証拠で判定**　暗記と手順の項目は有効な正解が三問続いたとき、概念と設計の項目は自分の言葉で説明できたときに習得済みになります。誤答の後の一問の正解や、直前に見た問題への再回答だけでは習得済みになりません。説明が問題の上に出ているカードでの正解も数えません。記録済みの進み具合は変えません（[ADR 0029](docs/adr-0029-mastery-needs-real-evidence.md)、[PR 28](https://github.com/johana425a/mult/pull/28)）。
- **コースを最後まで進める**　章末テストがまだ教えていない章の問題を出す、まとめを閉じると次の章へ進めない、期限の来た復習が終わらないなど、学習が途中で止まる原因を直しました。生物学以外の科目でも、問題文が用語の一覧に合わないという理由で拒否されなくなりました。「あと三問」と頼めば、その数だけ出題します（[ADR 0029](docs/adr-0029-mastery-needs-real-evidence.md)、[PR 28](https://github.com/johana425a/mult/pull/28)）。
- **記述の答えを意味で判定**　個別学習の記述問題は、参考答案と文字を比べず、意味で判定します。カードには判定の理由と参考答案を表示します。判定を得られないときは不正解にせず、習得の記録も変えません（[ADR 0058](docs/adr-0058-written-answers-are-judged-by-meaning.md)、[PR 39](https://github.com/johana425a/mult/pull/39)）。
- **選んだとおりに進むコース**　最初の診断は、違う項目について一問ずつ聞きます。後回しにした項目の訂正を続けて求めることがなくなり、押した復習は必ず始まります。入力欄に書いた選択の答えも、カードと同じように採点します（[ADR 0029](docs/adr-0029-mastery-needs-real-evidence.md)、[ADR 0035](docs/adr-0035-mastery-course-flow.md)、[PR 28](https://github.com/johana425a/mult/pull/28)、[PR 39](https://github.com/johana425a/mult/pull/39)）。
- **選んだ教材から始まる授業**　授業は、コースに選んだ PDF や Office 文書を最後まで読んで始めます。カードの出典には、チューターがそのとき実際に得た箇所だけを載せます（[ADR 0044](docs/adr-0044-local-documents-read-in-full.md)、[ADR 0060](docs/adr-0060-lesson-sources.md)、[PR 39](https://github.com/johana425a/mult/pull/39)）。
- **問題カードを会話の中に表示**　個別学習の問題は、説明、図、選択肢、記述欄をそろえた一枚のカードとして会話の中に表示し、採点後も残します。小練習の結果は画面の言語で表示し、学習者の名前で指示が自動送信されることもなくなりました（[ADR 0038](docs/adr-0038-open-question-card.md)、[PR 32](https://github.com/johana425a/mult/pull/32)）。
- **以前の指示を忘れにくく**　「以後は表を使わない」のような指示を原文のまま取り出し、質問のたびにモデルへ渡します。表や絵文字の禁止と、文字数の上限は、守られていなければ一度だけ書き直しを求めます（[ADR 0031](docs/adr-0031-learner-requirements.md)、[PR 29](https://github.com/johana425a/mult/pull/29)）。
- **長い会話を続ける**　自分の API キーを使う長い会話が途中から失敗し続ける問題を修正しました。履歴は、これから使うモデルの上限に合わせて要約し、学習者が書いた文章を原文で添えます。API キー、残高、モデル名、内容の長さの問題には、それぞれの対処を表示します（[ADR 0036](docs/adr-0036-long-conversations-and-turn-continuity.md)、[PR 33](https://github.com/johana425a/mult/pull/33)）。
- **回答と添付を失わない**　再生成しても、新しい回答が完成するまで元の回答を残します。失敗や停止の後も、質問に付けた画像とファイルが残ります。回答の途中でパソコンがスリープしても、復帰後に続きから進みます。書きかけの回答は 1 秒ごとに保存し、バックエンドが途中で終了しても残します（[ADR 0036](docs/adr-0036-long-conversations-and-turn-continuity.md)、[PR 33](https://github.com/johana425a/mult/pull/33)）。
- **添付資料を最後まで読む**　長い添付資料の先頭だけを見て答えることがないよう、残りを自分で読むようモデルに伝え、全文を分けて渡します。32,000 文字を超える貼り付けは切り捨てず、会話の入力欄ではファイルとして添付します。約 12 MB を超える添付で接続が切れる問題も直しました（[ADR 0037](docs/adr-0037-attached-source-reading.md)、[PR 32](https://github.com/johana425a/mult/pull/32)、[PR 36](https://github.com/johana425a/mult/pull/36)）。
- **読書の画面**　Word は見出し、Excel はシート、PowerPoint はスライドごとにまとめて表示します。フォントを埋め込んでいない PDF が真っ白になる問題も直しました。取り込めないファイルには、その理由を示します（[ADR 0042](docs/adr-0042-reading-file-layout.md)、[ADR 0051](docs/adr-0051-reader-text-layout.md)、[PR 39](https://github.com/johana425a/mult/pull/39)）。
- **本、図、ノート、知識ベース**　本は資料を最後まで読んで書き、書いている間のメモと修正を残します。モデルが書いた Mermaid などの図は、描けない書き方を直してから描きます。ノートは受け取った時点で保存します。知識ベースは、読めない資料があってもほかの資料を検索できます（[ADR 0043](docs/adr-0043-book-generation.md)、[ADR 0045](docs/adr-0045-drawings-as-models-write-them.md)、[ADR 0046](docs/adr-0046-knowledge-base-reliability.md)、[ADR 0047](docs/adr-0047-notes-kept-and-read-in-full.md)、[PR 39](https://github.com/johana425a/mult/pull/39)）。
- **添付資料の読み取り**　パスワード付き、破損、文字のないファイルは、それぞれの理由を伝えます。大きな PDF を読んでいる間に、ほかの会話が止まらなくなりました。200 ページの PDF で回答が始まるまで約 55 秒かかっていた、使わない画像の作成もなくしました（[ADR 0034](docs/adr-0034-deeptutor-upstream-fixes.md)、[PR 35](https://github.com/johana425a/mult/pull/35)）。
- **問題と調査レポート**　問題や節の一部が作れなくても、できた部分を残し、足りない数や箇所を示します。必ず失敗していた簡易モードのレポートも動きます。失敗した検索や結果のない検索は、出典に並びません。まだ採点していない記述式の解答は、誤答として数えません（[ADR 0040](docs/adr-0040-quiz-and-research-replies.md)、[PR 35](https://github.com/johana425a/mult/pull/35)）。
- **調査レポートのやり直し**　失敗したレポートや、書けなかった章のあるレポートは、調べ終えた内容を使って書き直せます（[ADR 0062](docs/adr-0062-research-report-retry.md)、[PR 39](https://github.com/johana425a/mult/pull/39)）。
- **自分の資料を出典にする調査レポート**　講義資料から書いたレポートに「出典が見つからない」という誤った注意が付き、出典の記号が文字のまま表示されていました。読んだ資料を番号とページで示し、長い資料も最後まで読みます。希望した長さは各章に割り振ります（[ADR 0087](docs/adr-0087-lectures-are-sources.md)、[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **書いた数だけの問題**　「4 問：選択問題 2 問、正誤問題 1 問、計算問題 1 問」のように全体と内訳を書くと、足し合わせて 8 問を作っていました。書いた数だけを作ります。選択肢のない質問では、記述欄が最初から開きます（[ADR 0050](docs/adr-0050-settings-and-surfaces-in-chat.md)、[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **答えとモデルの下書きを先に見せない**　問題の前置きや作業の一覧に、計算の答えや正解が出ていました。前置きは資料とページだけを示します。記述の答えの「AI 評価」と Co-Writer の途中の文章に出ていた、モデルが考えている途中の文も表示しません（[ADR 0040](docs/adr-0040-quiz-and-research-replies.md)、[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **GPT-6 への対応**　GPT-6 では、接続テストも会話もすべて失敗していました。モデルが受け付けない設定を、名前の版番号とサービスの返答から判断します（[ADR 0057](docs/adr-0057-what-openai-models-accept.md)、[PR 39](https://github.com/johana425a/mult/pull/39)）。
- **アプリの決まりをどのモデルにも届ける**　思考の強さを選んだ OpenAI のモデルには、「資料を開いてから答える」「ページを示す」「調べていないことを調べたと書かない」といったアプリの決まりが届いていませんでした。チャット、読書、個別学習のすべてで届くようにしました（[ADR 0084](docs/adr-0084-rules-reach-every-model.md)、[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **本と読書の道具を OpenAI のモデルでも**　OpenAI の API キーを使うと、本、読書中の小テスト、翻訳、単語、図の作成が必ず失敗していました。JSON での回答を頼む設定を、OpenAI が今使っている形式で送ります（[ADR 0057](docs/adr-0057-what-openai-models-accept.md)、[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **DeepSeek の思考の強さ**　DeepSeek のモデルで選んだ「低」などの強さが、要求に入っていませんでした。選んだ強さを送り、モデルの設定画面には、そのモデルが受け付ける強さだけを並べます（[ADR 0086](docs/adr-0086-what-deepseek-models-accept.md)、[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **資料と照らし合わせた授業**　作った授業を資料と照らし合わせて直します。例題の計算とグラフはプログラムが受け持ち、図は途中で切れずに入ります。8 ページの講義資料から作った授業は、19 ページから 9 ページになりました（[ADR 0059](docs/adr-0059-lessons-made-to-be-learned-from.md)、[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **スキャンした資料**　表の数字をページ番号として消すことがなくなり、二段組のページと見開きのページを正しい順に読みます（[ADR 0083](docs/adr-0083-scanned-pages-by-place.md)、[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **数式、化学式、コード**　学習目標の名前、選択肢、結果の数式が、記号の並びのまま表示されなくなりました。化学式が赤いエラーになる問題と、回答のコードから行が消える問題も直しました（[ADR 0085](docs/adr-0085-plain-names.md)、[ADR 0078](docs/adr-0078-answers-as-written.md)、[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **初めて学ぶ人には説明から**　「まったく学んだことがない」と書いた学習者には、問題を出す前に説明します。学習目標のページのボタンから、最初の説明がすぐに始まります。以前は、目標を決めた会話に戻るだけでした。資料にある内容を「資料にない」と答える問題と、選んだ会話を「読めない」と答える問題も直しました（[ADR 0029](docs/adr-0029-mastery-needs-real-evidence.md)、[ADR 0060](docs/adr-0060-lesson-sources.md)、[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **会話の約束と書きかけの文**　チャットで頼んだリマインダーは、アプリを閉じた後でも、その会話に届きます。書きかけの文は会話ごとに残り、モデルからの質問にも後から答えられます（[ADR 0041](docs/adr-0041-scheduled-tasks-in-conversations.md)、[ADR 0071](docs/adr-0071-unsent-messages.md)、[ADR 0049](docs/adr-0049-open-questions.md)、[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **読んでいた場所に戻る**　資料を開き直すと、前に読んでいたページが開きます。本の続きができあがっても、読んでいる章から動きません。長い個別学習は、いちばん新しい問題の位置で開きます（[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **本の状態とモデルの一覧**　開いた章から書く本を「途中で止まった」と表示していました。今は待っている状態だとわかり、章と章の間でモデルを変えられます。本と作業スペースのアシスタントでは、モデルの一覧の名前が画面の端で隠れていました。空いている側に開きます（[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **操作できる図**　デスクトップ版では、操作できる図に「部品をダウンロードできない」という注意が必ず出て、Chart.js と d3 の図は空でした。アプリに入っている部品を読み込めるようにし、図を全画面でも開けます。授業の操作できるページも、数式をアプリの部品で描くので、ネットワークにつながらなくても表示できます（[ADR 0045](docs/adr-0045-drawings-as-models-write-them.md)、[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **作業スペースのアシスタント**　Enter で送信し、いちばん新しい回答まで画面が進みます。ツールの結果は折りたたみ、回答は見出しや表の形で表示します（[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **選んだ文の翻訳と Word への書き出し**　読書中の「翻訳」は、直前の回答ではなく、選んだ文を訳します。Co-Writer では、モデルが書いた数式がプレビューで式として表示され、Word に書き出したときも読める文字になります（[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **途中で終わった文章を完成として扱わない**　Co-Writer は、最後まで書けた文章だけを原稿に入れます。回答の中のファイルへのリンクを押しても、会話から離れません（[ADR 0074](docs/adr-0074-unfinished-text.md)、[ADR 0077](docs/adr-0077-links-to-files-in-answers.md)、[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **モデルの接続を一つの画面で**　サービスの追加、接続の確認、モデルの選択を一つの画面で終えられます。サービスは「通义」「智谱」などの中国語の名前でも探せます（[ADR 0081](docs/adr-0081-settings-where-the-learner-is.md)、[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **問題集とノート**　問題ごとに、自分の答え、参考答案、講評を表示します。問題の表は、列の名前が中国語でも、シートが複数でも取り込みます。ノートに保存した授業と小テストには、問題と解説も残ります（[ADR 0065](docs/adr-0065-question-bank-answers-and-reviews.md)、[ADR 0068](docs/adr-0068-a-learners-walk.md)、[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **一部の不具合で画面全体を止めない**　表示できないカードは、そのカードだけが理由を示します。削除の確認はアプリの中で行います（[ADR 0066](docs/adr-0066-a-fault-stays-where-it-is.md)、[ADR 0067](docs/adr-0067-questions-inside-the-app.md)、[PR 47](https://github.com/johana425a/mult/pull/47)）。
- **Web 検索、画像、音声**　チャットの Web 検索は、設定で選んだサービスを使います。検索に失敗したのに回答が触れていないときは、注記を付けます。生成した画像と動画はその場で表示し、読み上げと音声入力は失敗の理由を示します（[ADR 0056](docs/adr-0056-chat-web-search-with-the-learners-service.md)、[ADR 0055](docs/adr-0055-generated-media-is-shown.md)、[ADR 0024](docs/adr-0024-evidence-before-claims.md)、[PR 39](https://github.com/johana425a/mult/pull/39)）。
- **図のある資料からの授業**　自分のモデルで、図のある資料からも授業を作れます。作れないときは、残高不足やキーの誤りなどの理由を示します（[ADR 0052](docs/adr-0052-pictures-and-range-of-a-lesson.md)、[PR 39](https://github.com/johana425a/mult/pull/39)）。
- **モデルの記法をそのまま表示しない**　ツールの呼び出しや考えている途中の文を本文に書くモデルでも、呼び出しを実行し、思考を分けて表示します。`\frac` などの数式が崩れる問題も直しました（[ADR 0039](docs/adr-0039-model-output-forms.md)、[PR 35](https://github.com/johana425a/mult/pull/35)）。
- **使えない機能を選択肢に出さない**　インストーラーに部品が入っていない数学アニメーション（Manim）、パートナーの連絡先 8 種、知識エンジン 2 種は、すでに使っている場合を除いて表示しません。音声解説は、音声合成を設定したときだけ表示し、台本も保存します。音声入力と手元の動画には、同梱の ffmpeg を使います（[ADR 0034](docs/adr-0034-deeptutor-upstream-fixes.md)、[PR 35](https://github.com/johana425a/mult/pull/35)）。
- **中国語での利用**　英語に置き換わっていた DeepTutor の中国語のプロンプトと入力規則を戻しました。「选B」のような回答、中国語での小テストの依頼、中国語の問題表の取り込みが使えます（[ADR 0030](docs/adr-0030-deeptutor-chinese-language.md)、[PR 27](https://github.com/johana425a/mult/pull/27)）。
- **回答の言語**　回答の言語を選んでいない場合は、画面の言語で答えます。これまで初回起動時のシステムの言語で答えていた環境では、更新後に一度だけ切り替わります（[ADR 0034](docs/adr-0034-deeptutor-upstream-fixes.md)、[PR 35](https://github.com/johana425a/mult/pull/35)）。
- **進捗と警告の翻訳**　サービスが英語で返していた進捗、警告、失敗の文を、画面の言語で表示します。すべてのツールに中国語と英語の名前を付けました（[ADR 0032](docs/adr-0032-service-message-language.md)、[PR 32](https://github.com/johana425a/mult/pull/32)）。
- **操作に合わせた動き**　メニュー、ダイアログ、展開する欄、タブ、並べ替えなどに、開くときと閉じるときの動きを付けました。ダイアログを初めて開くときに、ページが一度空白になる問題も直しました。端末の「視差効果を減らす」設定では動きません（[ADR 0033](docs/adr-0033-interaction-motion.md)、[PR 31](https://github.com/johana425a/mult/pull/31)）。
- **会話の復旧**　実行基盤（Harness）が終了または停止しても、アプリを再起動せずに復旧します。ウィンドウを開いている間は、回答、画面、教室などのほかのサービスが終わった場合も、自動的に起動し直します。壊れた状態ファイルは別名で残し、起動を続けます。大きな画像を含む質問が上限で拒否される問題も直しました（[ADR 0025](docs/adr-0025-host-recovery-and-state-files.md)、[PR 22](https://github.com/johana425a/mult/pull/22)、[PR 36](https://github.com/johana425a/mult/pull/36)）。
- **設定と終了**　接続テストの失敗を、確認する場所と一緒に画面の言語で示します。保存していない設定があるときに終了しても、見えないプロセスが残って次に起動できなくなることはありません（[ADR 0053](docs/adr-0053-settings-in-the-learners-words.md)、[ADR 0050](docs/adr-0050-settings-and-surfaces-in-chat.md)、[ADR 0054](docs/adr-0054-quitting-always-ends.md)、[PR 39](https://github.com/johana425a/mult/pull/39)）。
- **動かないサイドバー**　会話や機能を選んだときに、左のサイドバーが縮んでから元の幅に戻る動きをなくしました。作業スペースを切り替えた後に会話の一覧が空になる問題も直し、開閉の動きをそろえました（[ADR 0026](docs/adr-0026-sidebar-remount-and-motion.md)、[PR 23](https://github.com/johana425a/mult/pull/23)）。
- **回転する点のマーク**　インストーラーと起動画面のマークは、線に広がらず、点の配置を保ったまま回転します。アンインストーラーにも同じマークを表示し、削除した割合に合わせて外側の点から消えます（[PR 21](https://github.com/johana425a/mult/pull/21)、[PR 24](https://github.com/johana425a/mult/pull/24)）。
- **r11.7 に欠けていた部品**　教室のデータベースと、エージェントによる PowerPoint の取り込みに必要なパッケージが r11.7 のインストーラーに入っておらず、これらの機能は動いていませんでした。同梱し、欠けたままではビルドできないようにしました。同じエラーを毎秒ログに書き続ける問題と、使われなくなった授業の素材が削除されない問題も直しました（[ADR 0028](docs/adr-0028-runtime-packages.md)、[PR 26](https://github.com/johana425a/mult/pull/26)）。
- **計算のたびに許可を求めない**　足し算や対数などの計算は、専用の計算機能で行います。これまでは、コマンドの実行を許可するかどうかを毎回尋ねていました。単位を先に書いてから計算するようモデルに伝え、結果のそばでも単位の確認を促します。付けた知識ベースについての質問では、コマンドでフォルダーを探さず、知識ベースを検索します（[ADR 0088](docs/adr-0088-arithmetic-without-permission.md)）。
- **キーをファイルに読める形で残さない**　OpenAI、Claude、検索などのキーと ChatGPT のサインインは、設定ファイルに平文で残っていました。Windows のアカウントで保護して保存するので、フォルダーをコピーされても、ほかの人やほかのパソコンでは使えません。前の版で入力したキーも、更新後に最初に読んだときに保護します（[ADR 0091](docs/adr-0091-keys-sealed-for-the-windows-account.md)）。
- **たくさんの資料を読み落とさない**　多くの資料を順に読む作業で、読み終えた資料が一覧の位置をずらし、次のページで一部の資料が飛ばされていました。一覧の順番を保ち、資料をファイル名で示します。読んだ後に変わったファイルは、読み直しが必要だと伝えます。300 件を読んだ後の質問に毎回付けていた約 27,000 文字の記録は、約 3,000 文字になりました。
- **探しやすいモデルの一覧**　OpenAI のモデルの一覧には、会話、音声、画像のモデルが約 90 件、順番なしに並んでいました。設定しているサービスに合いそうなモデルを先に、新しい順に並べます。名前からの推測なので、ほかのモデルも一覧に残します。
- **そのほかの修正**　フォルダーの移動後に作業スペースが操作できなくなる問題、コースを抜けた後のチャットが前のコースの授業として動く問題、英語のスキャン PDF の本文が透かしとして消える問題を修正しました（[PR 15](https://github.com/johana425a/mult/pull/15)）。

### 開発と配布の変更

- 依存パッケージに付いてくるだけで使わないファイルを、インストーラーから外しました。インストーラーは約 1.26 GB から約 0.98 GB に、ファイル数は約 83,000 から約 52,000 に、展開後の容量は約 3.08 GB から約 2.44 GB に減りました（[ADR 0027](docs/adr-0027-unused-payload.md)、[PR 26](https://github.com/johana425a/mult/pull/26)、[PR 37](https://github.com/johana425a/mult/pull/37)）。
- 起動のたびに繰り返していたスライドのプレビューの準備を、ビルドで一度だけ行うようにしました。教室の画面は、開いたときに読み込みます。Windows での起動時間の差は 1 秒ほどです（[ADR 0027](docs/adr-0027-unused-payload.md)、[PR 37](https://github.com/johana425a/mult/pull/37)）。
- Windows Defender の監視が有効なとき、インストールに時間がかかりすぎる問題を修正しました。インストーラー自身が何度も検査し直されていたためです。測定用の環境では、約 24 分から約 4 分半になりました。書き出したファイルは、これまでどおりすべて検査されます（[ADR 0027](docs/adr-0027-unused-payload.md)、[PR 26](https://github.com/johana425a/mult/pull/26)）。
- 証明書を設定すると、インストーラーと DeepSteam の実行ファイルに署名できるようになりました。証明書は未取得のため、公開中のインストーラーに署名はありません（[コード署名](docs/code-signing.md)、[PR 13](https://github.com/johana425a/mult/pull/13)）。
- DeepTutor の公式版から、v1.6.14 より後の修正 115 件を選んで取り込みました。版全体は入れ替えていません。取り込んだコミットと見送った修正は [ADR 0034](docs/adr-0034-deeptutor-upstream-fixes.md) にあります（[PR 35](https://github.com/johana425a/mult/pull/35)）。
- `backend-tests` ワークフローが、インストーラーと同じ Python 実行環境を使って Windows で Python のテストを実行します（[PR 15](https://github.com/johana425a/mult/pull/15)）。
- 自動では一度も実行されていなかった Host、作業用のツール、デスクトップ版の外枠、個別学習、授業のテストを、`backend-tests` ワークフローに加えました。動作の変更に追いついていなかったテストも直しています（[テストの自動実行](docs/release-workflow.md)）。

確認した範囲は[検証記録](docs/validation.md#main-after-r11-7)、残る課題は[対応状況](docs/project-status.md)にまとめています。

## r11.7：会話が途切れないようにした点

- **モデル側の失敗**　一時的な通信の失敗や応答の遅れは、画面に出さずに最大 2 回まで自動で再試行します。モデルの提供元がリクエストを拒否した場合は、履歴の不整合や対応していない画像などを直したうえで 1 回だけ送り直します。それでも答えられない場合は、途中までの回答を残し、落ち着いた一文と「再試行」を表示します。
- **出題カード**　モデルが 2 回続けて正しい形式の問題を作れなかった場合は、ほぼ正しい問題を自動で整えるか、同じ目標の以前の問題を使って、必ず答えられるカードで終わります。
- **接続と再開**　接続が切れても自動で再接続し、送信待ちのメッセージは同じ送信 ID で一度だけ送り直します。オフラインのときは回線が戻ってから再試行します。応答の開始が止まった場合や、アプリの終了・強制終了の後に開き直した場合も、途中までの回答を保存し、次のメッセージを送れる状態に戻します。
- **表示**　エラーコード、例外の文面、英語の提供元メッセージ、翻訳キーを学習者に表示しません。失敗時の文言は `web/lib/learner-failure.ts` が一元管理します（[ADR 0016](docs/adr-0016-learner-failure-owner.md)）。赤いエラー通知は廃止し、教材・書籍・作業スペースの各画面も同じ方針にそろえました。
- **Harness の処理**　進まなくなった Host のタスクは一定時間（既定 15 分、`DEEPSTEAM_HARNESS_STALL_SECONDS` で変更可）で停止し、再試行できる状態で終わらせます。
- **教室（OpenMAIC）**　一時的な通信の失敗は 1 回だけ自動で送り直します。

## r11.7：確認した範囲

実際の利用を想定した場面（二重送信、回答中の送信、停止と再生成、モードや主題の途中切り替え、オフラインからの復帰、提供元の遅延・拒否・認証切れ、空や長大な入力、古いカードへの回答、複数ウィンドウ、終了後の再開など）を、バックエンド 48 件、Harness 連携 44 件、画面側 43 件のテストで再現し、すべて合格しています。いずれも模擬の提供元とテスト用データベースによる確認です。インストール済みのアプリと実際のモデルでは確認していません。

## r11.7：インストーラー

r11.7 のインストーラーは、GitHub Actions のワークフロー `windows-installer` がリポジトリのソースだけからビルドし、別の新しい Windows 環境でインストール、起動、サービスの応答、停止、アンインストールまで確認します。タグ `r*` を付けると、確認を通ったインストーラーを下書きのプレリリースに添付します。公開は担当者が内容を確認してから手動で行います。リリースノートは [docs/release-r11.7.md](docs/release-r11.7.md) です。

インストール先に旧版がある場合、インストーラーは旧版を上書きせず、隣に `DeepSteam-r11.7` のようなフォルダーを作って新版を入れます。r11.7 では、旧版の学習記録は新版へ自動では移りません。

## 以前の更新：2026年12月21日のデスクトップ版（r11.6）

`2026.12.21-r11.6` は、[r11.6.8 公開時点のソース](https://github.com/johana425a/mult/commit/aef2c257f523c12860e93092483e822e2dcc753f) に、その後のデスクトップ版の修正を反映したものです。並行して開発が進んだ `main` とは別のブランチで管理しています。

## 会話を再開するとき

- 回答を再生成するときは、対象の発言までの履歴を使います。以前の回答やその後のやり取りが新しい回答に紛れ込むのを防ぎます。
- 接続が切れた場合は、処理の識別子と状態を照合します。入力や承認を待っている処理、完了した処理、中止された処理を区別し、重複した実行や古い通知による上書きを防ぎます。
- モデルの選択や推論の設定を、該当する会話の処理に引き継ぎます。失敗時には再試行の判断に必要な情報を残します。

詳しい手順は[会話の分岐と中断したタスクの復旧](docs/chat-control-followup.md)をご覧ください。

## 作業を任せるとき

- 作業フォルダーの指定と、コマンドやデスクトップの操作を許可する手続きを分けました。確認への回答が別の処理に渡らないよう、対象の作業スペースと処理を照合します。
- バックグラウンド処理の一覧、進捗、停止と完了後のファイルの受け取りを改善しました。
- 複数の画面から同じ処理を参照したときの応答の受け渡しと、終了時に残る処理の扱いを修正しました。

## 教材と動画を扱うとき

- 読書用の資料を登録した後の一覧更新と、作業スペースを切り替えた際の表示を修正しました。
- 動画サービスのセッションが失効した際の表示、再ログイン、ログアウト、字幕の取り込みとプレーヤーの更新を改善しました。
- 同じ学習目標の復習で独力で正解すると、以前の誤答が解消される処理を引き継いでいます。

## 収録範囲と確認方法

今回の公開物には、変更したプログラム、依存関係の固定情報、画面更新用のスクリプト、オフラインで実行できるテストが含まれます。確認の手順は[利用ガイド](GUIDE.md)と[回帰テスト](tests/r11/README.md)にまとめています。

一部の画面修正には、対応するビルドの生成済みファイルが必要です。別のビルドに適用する前に、対象と置換位置が一致することを確認してください。クリーンな環境からのインストーラーの再構築、実アカウントでの全機能の動作、新しい端末へのインストールは今回の確認範囲に含まれません。

[変更履歴](PROJECT-LOG.md)　｜　[ソースの由来](docs/source-provenance.md)　｜　[収録ファイルの一覧](PUBLIC-SOURCE-MANIFEST.json)
