# DeepSteam r11.9.1 Super（2026.12.24-r11.9.1super）

[中文](#中文) · [日本語](#日本語) · [English](#english-summary)

## 中文

r11.9.1 Super 是 r11.7 之后第一个公开的版本。r11.8、r11.8.1 和 r11.9 Super 只做过草稿，没有公开，它们的改动都在这一版里。

**这是预发布版。** 安装、升级和卸载在 GitHub 的 Windows 机器上自动测试过，还没有在家用电脑上装过。稳定版仍然是 r11.6.8。

### 和 r11.7 相比，最大的变化

**别的网站碰不到你的资料**

- 软件开着的时候，在同一台电脑的浏览器里打开的网站，以前有办法读到、改掉甚至删掉你的对话和资料。现在 DeepSteam 只回应自己的页面。r11.7 也有这个漏洞，所以建议尽快换成这一版。

**讲得更准**

- 同一个模型，直接问是对的，在 DeepSteam 里却会讲错基础知识。三个原因都找到并修好了。
- 回答写完以后，模型会自己再读一遍。发现错误，就在回答下面补一条“更正”。对话很长时，不会再把你很早以前说过的事误改成“没有提到过”。“个性化学习”里的讲解不会再读。
- 出好的题会再解一遍。参考答案有错就先改好，改不好的题会去掉，并告诉你去掉了几道。
- 出题和写报告时，不会把没看过的教材写成出处。出题时如果没有打开过任何资料，会写明题目是模型凭自己的知识出的。
- 公式能完整显示，太长的公式可以左右滑动。
- 教你“逐项对照原文”这样的做题步骤，不会再被误标成“未经查证”。
- 回答里运行过程序时，点“复制”或“朗读”只拿到回答本身。以前会把整段程序也带上。
- “37~42 ℃，pH 5~9”这样的范围会照原样显示。以前一行里有两个“~”，中间的字会被划掉。

**资料读得全**

- 长 PDF、Word、电子书和扫描件，会从头到尾读一遍并记下笔记，扫描的文字只识别一次。之后提问只翻用得到的几页，你说“读全文”时就读全文。
- 后来放进工作区文件夹的资料，再问的时候就能看到。以前只在第一次列一遍文件夹，之后一直用那份旧名单：新放进去的会说“没有看到”，删掉的却还在。
- 书里夹着空白页时，也能一次读好几页，并说清楚哪一页是空白的。以前碰到空白页，整段都会读不出来，要换着页码试很多次，又慢又多花钱。
- 上课时选好的资料打不开，老师会当场再读一次。还是不行，就告诉你原因和文件的位置。
- 以前读每个文件都先占 512 MB 内存，电脑内存紧张时，好好的文件会被说成“损坏”。现在文件多大就占多少。
- 把文件夹连到知识库时，只复制讲义这类资料。录像、录音、压缩包和程序留在原处，不再占满硬盘。
- 自己上传的视频和录音，点回答里的时间、点字幕、拖进度条，都能跳到那一秒。以前怎么点都停在开头。
- 智能写作导入 Word 时，公式、10⁻⁶ 这样的指数、脚注都会保留。以前公式会不见，10⁻⁶ 会变成 10-6。图片还带不进来，草稿会在原来的位置写明。Word 文件打不开时，会告诉你原因和该怎么办，以前只说“再试一次”。
- 草稿导出成 Word，上标、下标和表格里的加粗都对，每个编号列表都从自己的号码开始。公式也读得对了：以前“0.15·1/[S]”会写成“0.151/[S]”，反应箭头上的酶名会不见。图表标签里的公式也一样修好了。
- 图表坐标轴上的数字和电子书的翻页箭头，在深色主题下也看得清了。“琉璃”主题的菜单和弹窗不再透出下面的字。

**照你说的做**

- 写书会照你的原话来：每章多少字、几道题、要不要选择题、用什么语言。每章的“写作要求”在开写之前就能看到，也能改。
- 出题的数量照你写的来，也认得“名词解释 5 个、简答 3 道、论述 1 道”这种写法。一次最多 50 道，要得更多时会告诉你怎样接着出。
- 报告的长度也照你写的来。
- 互动课最后的小测也听你的：说“不要小测”就不加，说“最后出 10 道单选题”就是 10 道。以前会硬加一页，题数也只到 5 道。
- 写报告时说了“不要联网”，就不会再去查网页和论文，报告开头会写明内容没有查证过。

**更快、更省钱**

- 对话越聊越长时，已经过期的内容不再反复发给模型。同一段 22 轮的对话，最后一问发送的内容从约 3 万 token 降到约 1.2 万。
- 上课时不再每一步都先查一遍操作说明。用 GPT-6.2 sol 时，老师讲完一小段大约要 10 秒。
- 打开旧对话放着不动，不再白白占用处理器。
- 几百条消息的超长对话（比如从别处导入的），不再每问一句就让整个软件停住二十多秒。
- 有一千多个对话时，“聊天记录”这一页几秒就能打开。以前在没有显卡加速的电脑上会卡住两分多钟。
- 阅读资料超过 200 份，或者资料组超过 100 个时，更早的也会列出来。以前看不到也搜不到，像丢了一样。
- 题库里有几千道题时，在提问框里挑题不再卡住。以前打开选择窗口要停好几秒，每勾一道题又要停几秒。
- 互动课做到一半删掉，正在写的那一页会马上停下，不会写完再收费。
- 互动课里，图上画了线或箭头的那一页，不会再因为图的高度差了零点几就整页重写。以前常常要多花一两次钱，还可能把图丢掉。路线图里两个框只是挨在一起，也不会再被换成一页文字。

**关掉软件也不怕**

- 读资料、写书、上传知识库、整理记忆做到一半，关掉软件甚至死机都没关系。重新打开后会从断掉的地方接着做，做完的部分不会再花一次钱。
- 文件正好被杀毒软件检查的那一瞬间，不会再被当成空文件。以前碰巧遇上，界面设置、课程、标注或书的进度可能会丢掉一部分。
- 连接模型、读资料、做后台任务，现在整个软件都走同一套，由 Harness 统一管理模型和排队，不再每个功能各做一份。

**对话不会问到一半就废掉**

- 对话太长、某句话被模型公司的安全检查挡住，或者中途换了模型，后面的问题都能接着问。以前这个对话从此每一问都报错。
- 余额用完、密钥填错、问得太频繁，会分别说清楚是哪一种。

**更多电脑上都能用**

- 没有 D 盘的电脑上，出题和写报告以前一开始就会失败，因为普通的 Windows 不接受太长的文件路径。装在 D 盘时，写报告时查网页、从试卷 PDF 出题和音频讲解也会失败。这些都修好了。
- Windows 账号名里有带重音的字母（比如 José），或者在英文、日文的 Windows 上装进中文名字的文件夹，以前会装不好或者打不开。现在都可以了。
- 因为端口被占用而打不开时，提示会说对原因，让你退出另一个版本的 DeepSteam，或者重启电脑。以前会错怪“python.exe”，或者说文件夹没有权限。
- 有些杀毒软件、备份和搜索程序会马上打开刚写好的文件。以前碰上这种情况，安装会中断，软件可能打不开，提问和添加资料也可能报错。现在安装程序和软件都会等一下再试。第一次打开新版、正在搬旧记录时碰上，也会等一下再接着搬；对方一直不放开时，会请你稍等再点“重试启动”，以前是直接丢下那一部分。
- 很慢的电脑上，以前有一个部分 60 秒内没启动好就会被强行关掉，整个软件都打不开。现在只要它还在动，就会继续等。

**OpenAI、DeepSeek 和其他模型服务**

- 用 OpenAI 的密钥时，写书、阅读中的小测验、翻译、生词和图解不再失败，GPT-6 可以正常使用。
- 给 DeepSeek 选的思考强度真的会生效。
- 上课用你选的那个模型，不再总是用默认的模型。
- 设置里能选的服务，有 24 种以前连接测试能通过，一提问却说“还没有可用的模型”，例如 AiHubMix、阶跃星辰、小米 MiMo、火山引擎 Coding Plan、NVIDIA NIM，以及在自己电脑上运行的 Ollama 和 LM Studio。现在能正常提问了。
- 选的模型不支持工具调用时，会直接告诉你换一个模型，不再让你“换个说法”。

**新面貌**

- 两个有风景的主题：“春江花月夜”和“江花红胜火”。
- 打开软件先看到“今天”：该复习的、接着要学的、最近做错的。

完整的清单在 [RELEASE.md](https://github.com/johana425a/mult/blob/main/RELEASE.md#main-after-r11-7)（日文）。

### 安装和升级

1. 下载 `DeepSteam-Setup-2026.12.24-r11.9.1super-x64.exe`，约 1 GB。需要 64 位的 Windows 10 或 11。
2. 退出正在运行的旧版，再运行安装程序。还没有代码签名，所以 Windows 可能会拦一下：点“更多信息”，再点“仍要运行”。
3. 打开新版。

新版装在单独的文件夹里，不会覆盖旧版。第一次打开时，它把学习记录、复习安排、对话、工作区、课程和设置都复制过来，旧版原样不动。新版万一有问题，随时可以回去用旧版。

第一次用 DeepSteam 的电脑，软件里的页面先是英文。点左下角的 Settings，把 Interface language 和 Model output language 都改成中文就行。从旧版升级会沿用你原来的语言。

**只有一样东西要重新填：** MCP 服务器设置里写的令牌（token）。API 密钥和 ChatGPT 登录会一起带过来。

**请不要安装 r11.8 和 r11.8.1 的草稿。** 它们从旧版搬记录之后，对话会打不开。这一版已经修好了。r11.9 Super 的草稿也不用装，它的内容这一版里都有。

### 还没有修好的

- 便宜的小模型（例如 `gpt-6-luna`）偶尔还会讲错或算错，回答下面的“更正”也不能保证全部找出来。重要的内容，建议用 `gpt-6.2-sol` 这一级的模型。
- 旧版里已经排好计划的书，点“强制重新生成”仍然照旧的计划写。想按新的字数和要求写，请新建一本书。
- 模型公司限制使用次数时，聊天里还看不到什么时候恢复。
- 有的模型看不了图，软件却不知道，例如经 OpenRouter 用 glm-4.6 或 kimi-k2。给它发过图片以后，这个对话后面的问题都会失败。新开一个对话，或者换一个能看图的模型就行。
- 问整本扫描教材里的内容，第一次要先识别文字，可能要等几分钟。同一页以后再问就快了。
- 让它“画个图”时，有时会用文字和符号拼出一张，不是真正的图片。
- 做互动课时说好要几页幻灯片，内容放不下的那一页会分成两页，所以可能多出一页。
- 电脑上的代理软件关掉以后，提问会提示“网络刚才断开了一下”，点“继续”也没有用，其实是连不上模型。这时请先检查代理和网络。
- 正在等模型回答的那一刻软件被强行关掉，这一次提问可能会多收一次费。
- 用 Ollama 时，它默认只给模型 4K 的上下文，装不下 DeepSteam 的一次提问。请先在 Ollama 的设置里把 Context length 调到 32K 以上。
- 智能写作导出 Word 时，公式是普通文字，不是 Word 里能修改的公式。
- 互动课里的编程练习页要联网才能运行。
- 回答里做出来的文件放在很深的文件夹里。在软件里看和下载都没问题；自己在资源管理器里找到它再打开时，文件名太长的可能打不开。

### 没有测试过的

- 家用的 Windows 电脑，以及笔记本合上再打开以后的情况
- 真实的杀毒软件和备份程序。测试时用的是一个自己写的程序，它会把每个新文件都占住一会儿
- 真实的 Claude、Gemini、Azure 模型，以及用 ChatGPT 账号登录的连接。Kimi、GLM、通义、火山引擎等只用模拟的服务测试过
- 真实的语音服务和图片生成服务，以及 YouTube、哔哩哔哩这类网上的视频
- 微软的 Word。导入和导出的 Word 文件是用 LibreOffice 打开检查的

## 日本語

r11.7 の公開後に `main` へ入った変更をすべて含む版です。r11.8、r11.8.1、r11.9 Super は下書きだけで、公開していません。

**プレリリースです。** ビルド、新規インストール、旧版からの引き継ぎ、アンインストールは、GitHub Actions の Windows 環境で自動確認しています。家庭のパソコンでは確認していません。安定版は引き続き r11.6.8 です。

- **ほかのウェブサイトから守る**　DeepSteam が動いている間は、同じパソコンのブラウザーで開いたウェブサイトが、会話や資料を読み、変更し、削除できました。r11.7 にもある問題です。DeepSteam 自身のページにだけ答えるようにしました（[ADR 0017](https://github.com/johana425a/mult/blob/main/docs/adr-0017-host-permission-owner.md)）。
- **後から入れた資料**　ワークスペースのフォルダーに後から入れた資料が、一覧に出ませんでした。質問のたびにフォルダーを見直します（[ADR 0092](https://github.com/johana425a/mult/blob/main/docs/adr-0092-a-task-with-many-files.md)）。
- **正しい説明**　同じモデルに直接聞くと正しいのに、DeepSteam の中では間違える原因を三つ直しました（[ADR 0093](https://github.com/johana425a/mult/blob/main/docs/adr-0093-a-question-is-read-before-it-is-answered.md)）。回答と問題は、書き終えた後に同じモデルがもう一度確かめます（[ADR 0098](https://github.com/johana425a/mult/blob/main/docs/adr-0098-an-answer-is-read-again.md)、[ADR 0095](https://github.com/johana425a/mult/blob/main/docs/adr-0095-a-question-is-read-again.md)）。
- **資料を一度だけ、最後まで読む**　どの機能も同じ読み取り結果とメモを使い、文字認識も一度だけです（[ADR 0103](https://github.com/johana425a/mult/blob/main/docs/adr-0103-one-reading-of-a-document.md)、[ADR 0099](https://github.com/johana425a/mult/blob/main/docs/adr-0099-plans-from-whole-materials.md)）。
- **頼んだとおりの本**　学習者の言葉、章の長さ、言語が、書くすべての段階に届きます（[ADR 0109](https://github.com/johana425a/mult/blob/main/docs/adr-0109-a-book-in-the-words-of-whoever-asked.md)）。
- **長い会話と授業を軽く**　置き換わった古い状態を送り直さず、授業の操作の定義を最初から渡します（[ADR 0110](https://github.com/johana425a/mult/blob/main/docs/adr-0110-what-every-request-carries.md)）。
- **一つの実行基盤**　モデルへの接続とバックグラウンドの作業を Host がまとめて受け持ち、資料の読み取りも入口を一つにしました。アプリを閉じた後も、続きから進めます（[ADR 0100](https://github.com/johana425a/mult/blob/main/docs/adr-0100-the-host-calls-the-model.md)、[ADR 0104](https://github.com/johana425a/mult/blob/main/docs/adr-0104-one-scheduler-for-background-work.md)）。
- **選べるサービスのどれでも質問できる**　設定で選べるサービスのうち 24 種類（AiHubMix、StepFun、Xiaomi MiMo、Ollama など）は、接続の確認に合格しても質問できませんでした。どれでも質問できるようにしました（[ADR 0101](https://github.com/johana425a/mult/blob/main/docs/adr-0101-one-name-for-a-failure-and-one-record-of-use.md)）。
- **ほかのプログラムが開いているファイルと、遅いパソコン**　ウイルス対策ソフトなどが書いたばかりのファイルを開いているときも、インストールと起動が止まらないようにしました（[ADR 0034](https://github.com/johana425a/mult/blob/main/docs/adr-0034-deeptutor-upstream-fixes.md)）。起動に時間のかかるパソコンでは、動いている間は待ちます（[ADR 0025](https://github.com/johana425a/mult/blob/main/docs/adr-0025-host-recovery-and-state-files.md)）。
- **旧版からの引き継ぎ**　引き継いだ会話が開かない問題を直し、API キーと ChatGPT のサインインも引き継ぎます。入力し直すのは、MCP サーバーの設定に書いたトークンだけです（[ADR 0108](https://github.com/johana425a/mult/blob/main/docs/adr-0108-stored-conversations-in-their-folders.md)、[ADR 0091](https://github.com/johana425a/mult/blob/main/docs/adr-0091-keys-sealed-for-the-windows-account.md)）。

r11.8 と r11.8.1 の下書きは使わないでください。旧版から引き継いだ会話が開けなくなります。

残っている問題と、確認していないことは、上の中国語の節にあります。変更の一覧は [RELEASE.md](https://github.com/johana425a/mult/blob/main/RELEASE.md#main-after-r11-7) です。

## English summary

Pre-release of DeepSteam r11.9.1 Super for Windows 10/11 x64, the first public version after r11.7. While an older version runs, a website that is open in a browser on the same computer can read, change and delete chats and materials; this version answers its own pages only. It lists a workspace folder as it is now, not as it was the first time. It also fixes three causes of wrong explanations that the same model did not give when asked directly, reads every material once and to its end, writes books in the length, language and form that was asked for, no longer sends outdated state with every question, and goes on with reading, books, uploads and memory updates after the app was closed or killed. One part of the app now makes every connection to a model, and 24 services of the settings list that never took a question, such as AiHubMix, StepFun and Ollama, now do. Installing and starting go on when a virus scanner holds a new file open for a moment, and when the computer is slow. Learning records, chats, workspaces, settings, API keys and the ChatGPT sign-in come over from r11.6.8, r11.7 or r11.8.1 on first launch; the older installation stays unchanged. Tokens in MCP server settings must be entered again. Do not install the drafts of r11.8, r11.8.1 and r11.9 Super. Not yet checked on a home computer, nor with Claude, Gemini, Azure or a ChatGPT account.
