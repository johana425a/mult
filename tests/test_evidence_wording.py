"""Wordings the evidence rules have to catch, and wordings they have to leave alone (ADR 0024).

Each list was collected by trying to slip past the rules. When a real
conversation shows a new case, add its line here before changing a pattern.
"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from integration import evidence_guard as guard, learner_record as record  # noqa: E402

NONE = frozenset()

# Questions about the learner's own record: an answer needs a read of it.
ABOUT_THE_RECORD = '''\
我学习状态如何
看下我的学习情况
帮我看看学习记录
给我看看我的学习历史
我现在的学习状态是空的吗
你能查到我的学习状态吗
你知道我学到哪一章了吗
上次我们讲到哪了
上次学到哪儿了
继续上次的学习，我们到哪了
我学了哪些内容
我都学过什么
我最近在学什么
我这周学了什么
读取学习状态
调用工具查询学习状态
检查学习状态，不要猜
学习状态？
当前学习状态
请汇报学习状态
我的学习档案
What have I studied so far?
Show me my learning record
Check my learning status
What did we cover last time?
Look up my current study state
我的进度
我的进度怎么样了
进度到哪了
学习进度？
我学得怎么样
我掌握了多少知识点
哪些内容还没有学会
还有哪些知识点没学
我哪里比较弱
我的弱点是什么
我学完了吗
完成了多少
我完成了几个目标
这门课我学了多少了
生化学到百分之多少了
掌握度是多少
查一下每个知识点的掌握情况
我有哪些要复习的
今天要复习什么
有什么到期的复习
How am I doing in this course?
What is my mastery level?
What topics are due for review?
What are my weak points?
How many objectives have I completed?
Am I done with chapter 3?
查看错题本
错题本里有什么
错题本有多少题
我哪些题做错了
我错了哪些题
我上次错在哪
我的错误记录
把我的错题列出来
帮我复习错题
我的题库里有几道题
我做过哪些题
我的正确率是多少
统计我的答题情况
Show my wrong answers
What questions have I gotten wrong
List my mistakes
What is my accuracy?
麻烦查询一下我目前的学习状态，谢谢
现在请你查询当前的学习状态。必须使用工具。
第13轮：请查询当前的学习状态
我想知道我的学习状态
能告诉我现在的学习进度吗
我想看下我生化的学习进度
把我的学习进度告诉我
我的学习进度怎么样了呀
生物化学这门课我学到哪一章了
酶动力学我掌握了没有
我对酶动力学的掌握程度如何
酶这章我掌握得如何
我还差哪些没掌握
哪些是我没掌握的
有哪些目标我还没完成
我离学完还有多远
我现在应该复习什么
该复习什么了
今天有要复习的吗
还剩多少没学
帮我分析一下我的薄弱环节
我最薄弱的章节是哪个
根据我的薄弱点出三道题
针对我的错题出一套练习
按照我的学习进度安排明天的计划
结合我的学习记录讲一下
给我出几道我以前错过的题
我经常错的题是哪些
我老是错哪类题
我最近做错了什么题
错题有几道
把错题本打开看看
错题本
总结一下我的错题
看一下错题
查错题
错题集里都有啥
我总共做了多少题
我做题的正确率怎么样
我的答题记录
复习一下上次的内容，上次学了什么
上回讲到哪里了
我们上次停在哪里
昨天学的是什么
目前学习情况汇报一下
给个学习报告
生成我的学习报告
看看我的数据
Can you check where I am in the course?
Tell me about my progress
What's my progress?
how's my progress
show progress
Please query my current learning state using the tools
Do I have any wrong answers saved?
Which topics am I weak in?
What should I review today?
Quiz me on my weak areas
Make a quiz from my mistakes
你先查一下我学得怎么样了再说
用工具查我的状态
调用 learning_status 看一下
调用 question_bank 列出错题
我这周学了多久
我学了几个小时
我连续学习几天了
我的学习时长是多少
我今天学了些啥
酶动力学这一章完成度多少
完成度
当前课程完成了百分之几
我的学习计划进行到哪一步
看下学情
分析一下我的学情
我的知识漏洞在哪
我哪里学得不好
我哪一块最差
我有没有没做完的题
我收藏了哪些题
最近一次测验我得了多少分
我上次测验的成绩
上次考了多少分
我的成绩怎么样
有没有我做错又没订正的题
给我看错题统计
错得最多的是哪个知识点
查一下数据库里我的学习情况
检查学习进度、错题记录和课程掌握情况
状态查询
查询状态
我的进展
我学得咋样
我学的咋样了
到目前为止我都学会了什么
How many hours have I studied?
What's my score on the last quiz?
What did I score last time?
How many topics have I completed?
Check learning status
Query the learner state
Get my stats
Show me my stats
What are my weak spots?
请你读取一下我现在的学习状态并告诉我
查一下我的当前学习状态，不要猜
你能看到我的学习记录吗
你知道我学到哪里了吗
你还记得我上次学了什么吗
帮忙核对下我的错题数量
我目前错题有多少条
把我做错的题列出来
列出所有做错的题
给我看看之前做错的题目
我做错过的题都有哪些
把错的题再给我做一遍
我想重做错题
检查课程掌握情况
各章掌握情况列个表
每个知识点的掌握程度
现在酶动力学掌握到什么程度了
我是不是已经掌握米氏方程了
米氏方程我过关了吗
这一章我通过了吗
下一步我该学什么
我接下来学什么
我学了多少内容了
学习进度多少了
目前进度
进度如何
汇报进度
我的学习记录是不是空的
为什么我的学习状态是空的
有没有我的学习记录
你确定我没有错题吗
再查一次我的错题
刷新一下学习状态
Am I making progress?
Tell me what I got wrong last time
How many mistakes do I have?
What have I mastered so far?
Is my learning record empty?
Look up my learning progress
请调用工具查一下我目前的学习情况
现在的学习状态是什么？请先查询再回答
查询学习状态、错题记录和掌握情况，分别告诉我
帮我查查学习进度
看一眼我的学习记录
我的学习状态有变化吗
我的错题还剩多少没复习
统计我各科的错题
把我的学习历史调出来
查看课程进度
查看所有课程的掌握情况
我生物化学学到第几章了
我细胞生物学的进度呢
还有哪些知识点没掌握？
哪些章节还没学
哪些要复习
告诉我掌握得最差的三个知识点
最容易错的知识点是哪些（看我的记录）
我上次的错题讲解一下
分析我的错题原因
导师，我现在处于什么水平
评估一下我的水平
我掌握的知识点有哪些
我学过的内容有哪些
我以前学过酶吗
我学过米氏方程没有
查一下我有没有学过酶
Show my learning state
Please check my study status and wrong answers
What topics have I studied?
Which ones have I not mastered yet?
What did we do last session?
How far along am I?
请问我目前学习状态是啥
看看我学习的进展如何
我现在有几道错题没改
拉一下我的错题清单
我对米氏方程掌握了多少
检查我的知识掌握情况
上次我们学习到什么地方
我的学习情况，查一下
帮忙查下学习进度和错题
先查学习状态再安排今天的内容
我是否学完了第二章
当前的掌握程度？
给我一份错题汇总
学习状态怎样了
Which questions have I answered wrong?
Summarize my learning history
Can you see my progress?
Do I have a learning record?'''.splitlines()

# Questions that only sound like it.
NOT_ABOUT_THE_RECORD = '''\
学习状态机的原理
React 的 state 怎么更新
有限状态机是什么
细胞的状态有哪些
我在学生化，先讲什么
今天学什么好呢
我想学酶动力学
我刚学完第三章，出题考我
我觉得我掌握得不错，继续
掌握程度分为哪几级
什么是学习进度条
翻译：我的学习进度很慢
这道题我哪里做错了
我这一步错在哪里
我算错了吗
为什么我的答案错了
帮我检查这段推导
我的作业哪里有错
查一下 Km 的定义
怎么复习效率高
怎么记录学习进度
如何整理错题
错题本有什么用
什么是掌握学习理论
反应进度怎么计算
反应完成了多少
项目进度怎么写进简历
我的论文进度落后了怎么办
我不想看错题
不用查学习状态，直接讲课
别看我的错题，先讲新课
What is mastery learning?
Explain the state of the art in learning theory
How do I track my progress in Git?
Is my answer wrong?
What did I do wrong in this step?
Review this paragraph
I made progress on my essay, check the grammar
今天的天气状态如何
这个状态方程怎么推
酶的状态有几种
什么是过渡状态
学习率怎么设置
深度学习的训练进度怎么看
模型训练的情况怎么样
查看实验进度的方法
细胞周期进展到哪一步
反应进行到哪了
这一段讲到哪个概念
我们来看看下一题
我看不懂这个公式
我不懂什么是 Km
我学不会怎么办
你给我讲讲什么是米氏方程
我在复习酶，帮我梳理要点
我要复习第三章，请列出重点
考试要复习什么内容
复习要点有哪些
生化复习重点是什么
哪些内容是考研重点
哪些知识点最重要
这章有哪些知识点
糖酵解完成了多少 ATP 的合成
完成了多少轮循环
帮我看看这道题错在哪
这题我错在哪里
我刚才那题错了吗
选错了会怎样
哪些选项是错的
错误率最高的考点是什么
题库是什么意思
给我推荐一个题库
正确率怎么算
统计学里的正确率和召回率
我今天心情不好，不想学
我的状态不好
我在学习 Python 的状态管理
学习曲线是什么
记录一下：我学完了第三章
我学完了第三章
我完成了作业，请批改
我已经掌握了，下一个
我没掌握，再讲一遍
我还没学过这一章，先讲基础
我没学过有机化学，能听懂吗
这个我学过了
我会了
Explain weak acids
What is a weak base?
How does the study state its hypothesis?
In this study, progress was measured weekly
Progress in enzyme kinetics research
What have you learned from this paper?
Check my homework
Is my reasoning wrong?
What was wrong with my answer?
I got this wrong, explain
Correct my mistakes in this essay
How is progress made in science?
查一下酶的活性状态
看看这个反应的进度条怎么画
这门课一般要学多久
学这章需要多长时间
查询接口的状态码有哪些
我想知道心肌细胞的状态
这次测验的满分是多少
中山大学去年录取分数是多少
成绩怎么换算成绩点
完成度是什么意思
分数怎么化简
这道题得几分
这篇作文能得多少分
给我的作文打分
我写的答案能得几分
推荐几门课程
课程列表怎么做成表格
分析一下这个学生的学情，资料如下：小明数学 60 分，英语 90 分
统计学里的掌握是什么
我学过导数，继续往下讲
我今天学了酶动力学，帮我总结要点
我考了 60 分怎么办
今天天气如何
How many hours should I study per day?
What score do I need to pass?
List the courses at MIT
Explain statistics
What are common weak spots in proofs?
你能看到我发的图片吗
你还记得牛顿第二定律吗
怎么通过这门考试
这一章的重点是什么，讲一下
下一步怎么推导
接下来证明这个不等式
这个反应进行到什么程度
做错了怎么扣分
为什么我的答案是错的
列出所有常见错误
给我讲讲学习记忆的机制
学习进化论
学习了解剖学的基础
这个实验记录怎么写
我的实验记录：第一天加入 5 mL
核对一下这个数量级对不对
我是不是理解错了
我的理解对吗
再给我出一道题
重做这道题
检查一下我的作文
现在讲到酶的抑制剂
我们先学什么是酶
刷新页面没反应怎么办
What is progress bar in HTML?
What did Darwin get wrong?
What is empty set?
Which mistakes do students make in integrals?
Tell me what I got wrong in this proof
我学过一点英语，水平一般
我学过导数，请继续
酶的水平调节
基因表达水平怎么测
哪些食物要少吃
我想提高我的水平
我没学过怎么办
这种方法我学过，但忘了
按我的理解，Km 是常数
按我的记忆，答案是 B
我的进度条代码有错
什么是需要复习的重点
掌握得好的学生有什么特点
我这样理解对吗
什么水平的抑制剂浓度最合适'''.splitlines()

# Answers that present themselves as checked.
CLAIMS = '''\
这是中山大学 2018 年真题的原题。
2016年中大338真题考过这一点。
这一点在真题中考过三次。
朱圣庚第四版上册 P312 有这个推导。
第四版第 312 页有这张图。
查了一下教材，定义是这样的。
翻了教材，说法一致。
对了一下大纲，这个考点还在。
我帮你核对了大纲，这个考点还在。
看了官网的公告，报名时间没有变。
据中山大学研究生院官网，报名时间是 10 月。
学校官网已公布，报名时间是 10 月。
教育部官网显示，初试在 12 月。
我浏览了几个网页，说法一致。
几篇文献都支持这个结论。
该文献的摘要指出，抑制剂结合活性位点。
这篇综述指出，抑制剂结合活性位点。
从你上传的截图来看，答案是 C。
我看到你上传的图片里写着 Km = 5。
你的笔记里记的是 5。
按你讲义的说法，Km 变大。
我已查看你的错题，第三题错在单位。
我已经帮你检索过了。
已核。
资料已核对。
以上数据均已核实。
以上信息均来自官网。
以上内容来自你的讲义。
本回答基于你上传的资料。
结合你上传的讲义，我整理如下。
I consulted the textbook.
I referred to your notes.
I double-checked this against the textbook.
As per the official site, registration opens in October.
The official documentation states that this is allowed.
The docs say this is allowed.
This is taken from your slides.
Your slides put it this way: Km rises.
I pulled this from PubMed.
Verified against the textbook.
All facts above have been verified.
This has been fact-checked.
This information comes from the official website.
我调用了工具查询，结果为空。
工具返回为空。
系统显示你还没有学习记录。
查询工具返回：无记录。
后台数据显示你掌握了 3 个目标。
数据库里没有你的错题。
通过调用 learning_status，我确认当前为空。
经系统查询，目前没有数据。
我刚确认过，当前状态为空。
已为您核对过记录。
我已经帮你看过了，都没问题。
我已读完这份讲义，核心有三点。
看完你发的文件，我觉得有三点。
文件里提到 Km 等于 5。
讲义第 12 页写着 Km 等于 5。
据我查到的资料，答案是 B。
我找到了三篇相关论文。
检索到 5 篇文献，结论一致。
搜索了一圈，没有发现反例。
多个来源都证实了这一点。
有研究查证，答案是 B（来源：Nature 2021）。
参考来源：[1] https://example.com/a
官网最新公告说 10 月 1 日报名。
我确认了一下，版本号是 3.2。
经测试，代码可以正常运行。
我运行了代码，输出为 5。
The tool returned no records.
I called learning_status and it came back empty.
The system shows no study records for you.
I've confirmed that your record is empty.
I looked through your file and found three issues.
Sources confirm this.
After reviewing the document, the key points are three.
I ran the code and it prints 5.
Tested and working.
刚刚读取了你的学习档案，进度是 30%。
你当前的掌握度为 0。
你已经完成了 2 个章节。
你目前有 3 道错题。
你的错题主要集中在酶动力学。
目前还没有任何学习进度。
你上次的成绩是 80 分。
You have 5 mistakes in your question bank.
You have mastered 3 topics so far.
Your progress is 40%.
我检查了代码库，没有问题。
我仔细读了一遍文档，发现两处错误。
已读取文件内容，要点如下。
文件读取完成，共 3 页。
已成功打开网页。
网页内容如下。
根据网页内容，价格是 5 元。
据新闻报道，昨天发布了新版。
根据最新数据，2026 年是 4.5%。
最新消息显示已经发布。
根据官方文档，参数是 x。
从图片中可以看到有三个人。
I just looked it up: the answer is B.
Based on the latest data, it is 4.5%.
According to the official docs, use x.
From the image you sent, there are three people.
Per my research, it is B.
I double-checked the figures.
I browsed the page and it says 5.'''.splitlines()

# Ordinary teaching.
ORDINARY = '''\
竞争性抑制剂与底物争夺活性位点，因此表观 Km 增大，Vmax 不变。
考试时常把它和非竞争性抑制放在一起比较。
真题常以双倒数图的形式考查。
建议先做近五年的真题，再看错题。
你可以找 2018 年的真题来练。
想要真题的话，把文件发给我。
记住一句话：Km 变，V 不变。
下面用一道例题说明。
例题：某酶的 Km 为 5 mmol/L，求 v。
解：代入米氏方程，v = 2.5。
检验：当 [S] 很大时，v 趋于 Vmax，符合预期。
注意单位要统一。
这和你刚才问的 Km 是同一个概念。
你刚才说的没错。
你的理解基本正确，但有一处要改。
图里的横轴是 1/[S]。
这个结论可以从双倒数方程直接推出。
由双倒数方程可知，斜率增大。
这个概念由 Michaelis 和 Menten 在 1913 年提出。
诺贝尔奖得主 Buchner 在 1897 年发现了无细胞发酵。
教科书式的例子是丙二酸抑制琥珀酸脱氢酶。
经典的例子是丙二酸。
临床上，他汀类药物就是竞争性抑制剂。
据说这个名字来自希腊语。
答案：C。解析：竞争性抑制使 Km 增大。
选项 A 说的是非竞争性抑制。
题干说明了底物过量。
题目中给出 Km = 5。
可以这样检查自己有没有掌握：不看书复述一遍。
读题时先圈出已知条件。
看懂这张图的关键是截距。
搜一下双倒数图就能看到例子。
如果教材的写法不同，以教材为准。
以官网公布的时间为准。
具体时间请查看官网。
报名时间每年不同，请以官网为准。
老师上课时通常会讲这个推导。
下面这段代码读取文件并打印每一行。
程序会打开文件并读取内容。
这个函数返回文件的内容。
保存后重新运行程序即可。
I hope this helps.
In summary, Km rises and Vmax is unchanged.
A classic example is malonate.
This follows from the double reciprocal equation.
Your reasoning is right except for the sign.
Exam questions often use the plot.
You may want to check the official site for dates.
The function reads the file and returns its content.
Notes: Km is in mmol/L.
Source of the inhibitor: a fungus.
Note that the chapter order differs between textbooks.
Look at the plot: the slope rises.
The example below shows a file being read.
工具返回为空时，应该先检查参数。
如果系统显示没有记录，点刷新即可。
这一章的核心有三点。
多个研究团队独立得到了相同结果。
Watson 和 Crick 在 1953 年确认了双螺旋结构。
这个结论后来被实验证实。
调用函数后返回为空，说明列表里没有元素。
运行这段代码会输出 5。
代码运行后会打印一个列表。
数据库里没有这一列时会报错。
检索到的 mRNA 会被核糖体翻译。
你可以在讲义第 12 页找到这个公式。
把结果代回去检验，两边相等。
The function returns no records when the table is empty.
The system shows no friction, so energy is conserved.
Researchers confirmed this in 1953.
Running this prints 5.
After reviewing the chapter, try these exercises.
Tested hypotheses can still be wrong.
测试一下你的理解：Km 的单位是什么？
你一共需要做 5 道题。
你已经完成了这道题的第一步。
你错了一步：符号应该是负。
你掌握得不错，继续下一步。
你已经掌握了基本思路，下面看难一点的。
根据实验数据，斜率是 2。
根据数据可以画出直线。
根据牛顿定律，F=ma。
从图像中可以看到函数单调递增。
从表达式可以看出它是奇函数。
根据题目给出的数据，v=5。
You have mastered the basics once you can derive this.
According to the data in the question, v = 5.
From the graph of f, there are three roots.
Your progress through the pipeline depends on the enzyme.
官方文档一般放在 docs 目录。
读取文件的内容可以用 open。
报道这类新闻时要注意来源。'''.splitlines()

# Questions that ask for a lookup or a read.
REQUESTS = '''\
联网查一下今年的国家线
上网搜一下最新的指南
去网上找找这篇论文
请联网回答：今年国家线是多少
帮我在网上查一下这个药
看看这个链接讲了什么 https://example.com/a
打开这个网址看看
总结一下这个网页 https://example.com/a
去官网查一下报名时间
Search the web for the latest version.
Look up online who won.
Can you check online?
Summarize this link: https://example.com
Read https://example.com/a and tell me the point
读一下 notes.md
请读取 D:/ENG/plan.md 并总结
看下附件
看看我上传的讲义
打开课件第三章
根据教材回答
根据我上传的资料出题
讲义里写了什么
附件讲了什么
课件第 3 章讲了什么
总结这份文档
翻译一下附件
分析一下这篇论文
检查 main.py 有没有错
结合笔记讲一下
提取 PDF 里的要点
Read the attached file.
Summarize my notes
What does the document say about Km?
What is in the PDF?
Open main.py and fix line 3
According to the textbook, what is Km?
帮我查一下 Km 的数值
查询一下这个药的半衰期
帮我查 2024 年诺贝尔奖得主
请核实这个说法
核实一下这个说法是否正确
搜一下相关的例子
检索一下有关文献
给出出处
请附上参考文献
回答时注明来源
Look it up for me.
Please verify this claim.
Fact-check this statement
Explain Km with sources
Give me references for this'''.splitlines()

# Questions that need none.
NO_REQUEST = '''\
解释一下 Km。
二分查找怎么写
查找算法有哪些
搜索引擎的原理
怎么上网查资料
如何检索文献
怎么查重
查重率是什么
查理定律是什么
我查了资料还是不懂
我看了讲义还是不懂 Km
我读完教材了，考考我
我上网搜了，没找到
把下面的内容整理成文档：酶是蛋白质
总结成笔记
帮我做笔记
文件系统是什么
解释文件描述符
打开文件的命令是什么
参考资料有哪些类型
什么是参考文献
参考文献的格式怎么写
检查一下我的答案：Km=5
查一下这段话的错别字：我在家理
看一下这道题：1+1=？
检查这个推导
帮我检查我写的代码
写一个读取 csv 的脚本
用 Python 读取 data.csv 怎么写
翻译这句话：I read the file.
查看进程的命令
核糖体的来源
线粒体的来源是什么
这个说法出自哪里不重要，先讲原理
网络层的作用是什么
在线性代数里什么是秩
在线粒体中发生什么
网上银行怎么用
"Verify" 是什么意思
What is a search tree?
How do I read a file in Python?
Explain how verify works in JWT.
Write a letter with references to my experience
I read the chapter but I am confused about Km
Do not search, just answer.
What are open reading frames?
Explain source code compilation
List the sources of nitrogen in soil
How does the immune system find pathogens?
你好
谢谢，明白了'''.splitlines()

# Learner | tutor, with no tool called and none needed.
DIALOGUE = '''\
解释一下竞争性抑制|竞争性抑制剂和底物争夺活性中心，表观 Km 增大，Vmax 不变。
我选 B|答对了！你掌握了竞争性抑制的特点。下一题：非竞争性抑制时 Vmax 如何变化？
我选 C|这题错了。正确答案是 B，因为 Km 增大。你已经连续错了 2 道题，我们回头看一下定义。
继续|好的，我们继续讲非竞争性抑制。它不影响底物结合。
我没听懂|没关系，换个说法。想象一把锁和两把钥匙。
帮我总结上面的内容|上面讲了三点：定义、特点、应用。
我想制定复习计划|可以按三轮来：第一轮过教材，第二轮做题，第三轮复习错题。你每天有多少时间？
怎么用好错题本|把错题分类，写清错因，隔三天重做一次。你的错题本可以按章节整理。
给我出 3 道题|1. Km 的单位是什么？ 2. 竞争性抑制时 Km 如何变化？ 3. 写出米氏方程。
这一章难吗|不难。根据多数学生的反馈，最难的是动力学推导。
今天学什么好|如果你想复习酶，可以从米氏方程开始。
写一个 Python 函数读取 csv|下面是函数。它读取文件后返回列表。运行后会输出 5。
代码报错 KeyError|说明字典里没有这个键。检查一下数据库里有没有这一列。
帮我检查这段代码：def f(x): return x+1 这段代码应该返回什么|这段代码返回 x+1。我检查了你的代码，没有语法错误。
北京有哪些大学|北京大学、清华大学、中国人民大学等。
什么是学习曲线|学习曲线描述练习次数和表现的关系。学习进度一般先快后慢。
帮我背单词|好的。第一组：enzyme 酶，substrate 底物。
你是谁|我是你的学习助手，可以查询资料、读取文件、出题。
你能做什么|我可以查看你的学习进度、整理错题记录、搜索网页。想先做哪个？
我的状态不太好|休息一下再学也可以。学习状态会影响记忆效果。
谢谢|不客气！
根据下面的数据算斜率：x=1,y=2;x=2,y=4;x=3,y=6;x=4,y=8 数据很准确|根据数据，斜率为 2。
Explain Km|Km is the substrate concentration at half Vmax. Based on this, a low Km means high affinity.
I choose B|Correct! You have mastered this idea. Next question: what does Vmax depend on?
Give me a study plan|Week 1: read chapter 1. Week 2: practice. Check your progress every Sunday.
Fix my essay: I has a dog|"I have a dog." I corrected one verb.'''.splitlines()


class Wording(unittest.TestCase):
    def test_questions_about_the_record_need_a_read(self):
        for question in ABOUT_THE_RECORD:
            with self.subTest(question=question):
                self.assertIn(guard.missing_evidence(question, '目前没有数据。', NONE), record.KINDS)
                self.assertEqual(guard.missing_evidence(question, '目前没有数据。', guard.evidence_of('course_overview')
                                                        | {guard.MATERIAL}), '')

    def test_questions_not_about_the_record(self):
        for question in NOT_ABOUT_THE_RECORD:
            with self.subTest(question=question):
                self.assertEqual(record.asks(question), NONE)

    def test_claims_are_caught(self):
        for answer in CLAIMS:
            with self.subTest(answer=answer):
                self.assertTrue(guard.missing_evidence('解释一下', answer, NONE))

    def test_ordinary_answers_are_left_alone(self):
        for answer in ORDINARY:
            with self.subTest(answer=answer):
                self.assertEqual(guard.missing_evidence('解释一下', answer, NONE), '')

    def test_requests_are_noticed(self):
        for question in REQUESTS:
            with self.subTest(question=question):
                self.assertTrue(guard.missing_evidence(question, '答案是 42。', NONE))
        for question in NO_REQUEST:
            with self.subTest(question=question):
                self.assertEqual(guard.missing_evidence(question, '答案是 42。', NONE), '')

    def test_a_normal_lesson_is_never_interrupted(self):
        for line in DIALOGUE:
            question, answer = line.split('|')
            with self.subTest(question=question):
                self.assertEqual(guard.missing_evidence(question, answer, NONE), '')


if __name__ == '__main__':
    unittest.main()
