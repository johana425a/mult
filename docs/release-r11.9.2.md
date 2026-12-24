# DeepSteam r11.9.2（2026.12.24-r11.9.2）

[中文](#中文) · [日本語](#日本語) · [English](#english-summary)

## 中文

r11.9.2 是 r11.9 Super 之后的修正版。没有新功能，只修“问着问着报错、卡住不动、答到一半没有下文”这类问题。每一个问题都先重现，再修好。

**这是预发布版。** 还没有在家用电脑上装过，模型服务都是用模拟的程序测试的。

### 和 r11.9 Super 相比

**模型服务和网络**

- 服务很忙，或者一分钟内问得太多时，会等一会儿自动再问，一般不用你点“重试”。等的时候会倒数还有几秒；要等好几分钟时，会直接告诉你。以前只说“模型这次回得比平时慢”。
- 连不上模型时，会告诉你检查网络、代理或者本机的模型程序。以前只说“网络刚才断开了一下”，点几次都没有用。
- DeepSteam 开着的时候，再打开、关掉代理软件，或者换它的端口，下一个问题就按新的设置走。以前每个问题都连不上，要重新打开 DeepSteam 才好。
- 只用 SOCKS 代理，或者代理软件用的是 PAC 模式，也能提问了。以前用 SOCKS 时每个问题都失败，用 PAC 时完全不走代理。
- 回答到一半换了 Wi-Fi 或 VPN，不到半分钟就会接着写。以前要等一分多钟。
- 接口地址填错、密钥多了引号、余额用完、当前网络被服务商拒绝，会各自说清楚原因。地址或密钥粘贴得不太整齐，也能直接用。
- 学校、公司的网络或者安全软件检查加密流量时，以前每一问都失败。现在电脑信任的证书，DeepSteam 也信任。

**长回答和爱思考的模型**

- 回答写到长度上限时会自己接着写，接缝处不会多字、少字。
- 小测、翻译、生词、标题、书的章节，以前遇到思考很久的模型会得到空白，或者等 45 到 120 秒就放弃。现在只要模型还在写，就一直等。
- 写报告、出题、改写、讲图的时候连接断了，会自动再问一次。
- 模型反复做同一个没有结果的步骤时，会停下来并告诉你，不会一直花钱。

**在自己电脑上运行的模型**

- Ollama 装不下整段对话时，会悄悄丢掉前面的内容，看上去却像正常回答。现在会先问清楚它能装多少：长对话会先缩短，实在装不下就告诉你要把 Context length 调到多少。换过端口的 Ollama 也一样。
- 模型不支持工具，或者看不了图时，会直接告诉你原因。以前发过一张图，这个对话后面的问题就全部失败。

**文件、磁盘和工作区**

- 硬盘满了，会说是硬盘满了。腾出空间以后，回答还在。
- 工作区的文件夹改了名、换了位置，或者 U 盘换了盘符，重新打开后对话都在，也能接着问。
- U 盘拔掉时，马上说明找不到文件夹。插回去再点一下就能继续，别的工作区不受影响。
- 对话记录、课程进度或者设置的文件坏了，软件照样能打开，把能读的内容救回来，坏掉的文件留在旁边。
- 杀毒软件或备份程序正好占着文件时，会等一下，不再误报“没有可用的模型”。

**资料和工具**

- AI 正在读资料或者搜索时，不会再误说“模型这次回得比平时慢”。
- AI 一次读很多页 PDF 时快多了。以前每一页都要单独等，文字版 6 页要 6 秒多，现在约 1 秒；扫描版快了约三成，识别过的页不用再等。为学习目标识别过的扫描页，AI 现在也搜得到。
- 附件太大时，会说清一个文件最多多少 MB、可以怎么办。在「设置 → 附件」里调高上限后马上生效；以前要重启，否则一发大文件连接就断。
- 开着 Clash 这类代理软件的 TUN 模式时，AI 以前一个网页都读不了，也没法把网页导入阅读。现在可以了。
- 开着系统代理时，直接连不上的网页会改走代理再读一次。以前浏览器能打开的网页，AI 却说读不到。
- 在很慢或者已经断开的磁盘上找文件，最多等 90 秒，然后换别的办法继续。以前会卡住 15 分钟。
- 搜索失败时，AI 会知道是“没搜成”，不会当成“没有找到”。
- 在资料里找不到你说的那句原话时，会明确说没有，不再把沾边的地方说成出处。

完整的清单在 [PR 94](https://github.com/johana425a/mult/pull/94)（英文）。

### 安装和升级

和 r11.9 Super 一样：先退出旧版，再运行安装程序。新版装在单独的文件夹里，第一次打开时把记录复制过来，旧版原样不动。安装包还没有代码签名，Windows 拦下来时，点“更多信息”，再点“仍要运行”。

### 还没有修好的

- [r11.9 Super 的说明](https://github.com/johana425a/mult/blob/main/docs/release-r11.9super.md)里“还没有修好的”，除了看不了图的模型、关掉的代理和 Ollama 这三条，其余仍然有效。
- LM Studio 和 llama.cpp 的上下文太小时，设置里的“连接测试”看不出来，要到提问时才会告诉你。

### 没有测试过的

- 家用的 Windows 电脑、笔记本合上再打开以后的情况、真实的杀毒软件和学校网络
- 真实的模型服务。本机的 Ollama 用真实的程序试过，模型是一个很小的

## 日本語

r11.9 Super の後の修正版です。新しい機能はありません。質問が失敗する、止まったままになる、回答が途中で終わる問題を直しました。どれも、先に再現してから直しています。

**プレリリースです。** 家庭のパソコンと、実際のモデルのサービスでは確認していません。確認には、サービスの代わりをするプログラムを使いました。

- **モデルのサービスとネットワーク**　混雑と回数の制限は、質問の中で待って頼み直します。つながらない、接続先が違う、キーが違う、地域や経路のために断られた、を別々に伝えます（[ADR 0101](https://github.com/johana425a/mult/blob/main/docs/adr-0101-one-name-for-a-failure-and-one-record-of-use.md)）。
- **長い回答と、長く考えるモデル**　長さの上限に達した回答は、自分で続きを書きます。短い作業も、モデルが書いている間は待ちます（[ADR 0057](https://github.com/johana425a/mult/blob/main/docs/adr-0057-what-openai-models-accept.md)）。
- **パソコンの中で動くモデル**　Ollama が黙って捨てる前に、実際の大きさを調べて会話を縮めます（[ADR 0036](https://github.com/johana425a/mult/blob/main/docs/adr-0036-long-conversations-and-turn-continuity.md)）。
- **ファイルと作業フォルダー**　ディスクがいっぱい、フォルダーの移動、壊れたデータベース、ほかのプログラムが開いているファイルに対応しました（[ADR 0025](https://github.com/johana425a/mult/blob/main/docs/adr-0025-host-recovery-and-state-files.md)）。

残っている問題と、確認していないことは、上の中国語の節にあります。変更の一覧は [PR 94](https://github.com/johana425a/mult/pull/94) です。

## English summary

A repair release after r11.9 Super, without new features. It fixes questions that failed, stood still or ended halfway: busy services, limits per minute, dead proxies, wrong addresses, long answers, models that think long, small windows in Ollama, full disks, moved workspace folders, damaged databases, and files that another program holds open. Each fault was reproduced first. It was tested with stand-ins for the model services, not on a home computer. The whole list is in [PR 94](https://github.com/johana425a/mult/pull/94).
